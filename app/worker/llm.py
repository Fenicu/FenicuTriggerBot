import asyncio
import base64
import json
import logging
import re

import aiohttp
from app.core.config import settings
from app.schemas.moderation import ModerationLLMResult
from app.worker.http import get_session

logger = logging.getLogger(__name__)

VALID_CATEGORIES = {"Drugs", "Porn", "Scam", "Violence", "PersonalData", "Safe"}

# 429 и весь 5xx-диапазон: сервер недоступен/перегружен/падает → retryable.
# 503 особенно: llama-server отдаёт его, пока модель грузится на cold-start.
# 4xx (кроме 429) — клиентская ошибка, retry не поможет → None.

# При параллельных запросах llama.cpp группирует их в один batch и общая
# латентность растёт по самому медленному слоту — клиенты режут sock_read
# раньше, чем модель доходит до ответа. Один in-flight запрос даёт GPU работать
# на полной скорости, без батчинговой пенальти.
_inference_semaphore = asyncio.Semaphore(1)

# @-led идентификатор: после не-слова идёт @ + ран word-chars.
# Специально без ограничения длины: формально валидный Telegram handle 5-32 chars,
# но мы также хотим резать «переростки» вида @aaa...40 -- иначе атакующий мог бы
# прятать токсичную подстроку внутри длинного фальшивого handle, минуя фильтр.
# (?<!\w) не трогает email (word char слева от @).
_USERNAME_RE = re.compile(r"(?<!\w)@\w+")


def strip_usernames(text: str) -> str:
    """Удалить все Telegram @username из текста.

    Нужно перед отправкой в LLM: маленькие модели ловятся на подстроки
    (например, «smert» внутри @smertyyk -> Violence), хотя сам handle -- это
    opaque-идентификатор, а не смысловой текст.
    """
    return _USERNAME_RE.sub("", text)


SYSTEM_PROMPT = (
    "You are a Telegram content moderation system. Your task is to classify "
    "user-submitted content (text and/or image) that will be stored as an "
    "automated reply trigger in a Telegram bot.\n\n"
    "Classify into EXACTLY ONE category:\n\n"
    '- "Drugs" — Sale, advertising, or distribution of illegal substances. '
    "Signs: price lists, shop contacts, bot links selling drugs, substance "
    "photos with intent to sell, coded language (❄️ 🍬 🌿 💎), stash/dead-drop "
    'instructions ("клад", "закладка"), graffiti with contacts (@username, URLs). '
    'Russian slang: "мефедрон", "скорость", "шишки", "гашиш", "амфетамин", '
    '"закладки", "кристаллы". Obfuscated: "м3ф", "ск", "a-pvp".\n'
    "Drug-shop branding and infrastructure is also Drugs, even without prices or substance names: "
    "logos, avatars or banners of a shop/store/operator/staff/team (SHOP, STORE, OPERATOR, STAFF, "
    '"магазин", "оператор", "селлер", "курьер"), especially with a city or region name, mafia/luxury/'
    "chemist imagery, test tubes, or piles of colorful crystals, powder or pills; directories of "
    '"partners"/sellers/shops per city ("ASTANA PARTNERS", "пока нет селлеров с данного города"); '
    '"TRIP REPORT"/"трип репорт" templates with SHOP / OPERATOR / TESTER / CITY fields. '
    "An ordinary business ad that names its real goods (clothes, food, services) is Safe.\n\n"
    '- "Porn" — Explicit sexual content: genitalia, sexual acts, masturbation, '
    "pornographic links/previews. ESPECIALLY flag any content that may involve "
    "or depict minors (CSAM) — this is the highest-priority violation. "
    "Does NOT include: artistic nudity, medical illustrations, memes without "
    "explicit content.\n\n"
    '- "Scam" — Recruitment for illegal activities, financial fraud, or deceptive promotion. '
    'Signs: "easy money no experience", courier/delivery jobs with suspicious '
    "pay, pyramid schemes, fake giveaways, phishing links. "
    "Cloaked/deceptive redirect: a link whose domain silently redirects to an UNRELATED domain — "
    "especially with affiliate-tracking parameters (affb_id, stag, cmp, prm, ref, aff) in the "
    "target URL — is a hallmark of spam/scam regardless of the final destination. "
    "Online gambling/casino/betting: links or promotions for online casinos, betting sites, "
    "slot games, registration pages with affiliate tracking (even without explicit advertising text). "
    'A list of casino/betting brand names with links or a promo code ("Плей Фортуна", "Pokerdom", '
    '"Booi", "Qzino", "промо при регистрации") is Scam. '
    'Russian: "работа курьером", "высокий доход без опыта", "лёгкие деньги", '
    '"прогулки по городу", "вакансия кладмен", "казино", "ставки", "выигрыш", "бонус при регистрации".\n\n'
    '- "Violence" — Threats, extremist content, terrorism propaganda, weapon '
    "sales/trading, graphic violence, calls for violence against individuals "
    "or groups. Signs: weapon photos with price tags, extremist symbols, "
    "beheading/torture imagery, death threats. "
    'Russian: "купить ствол", "заказать", "убью", propaganda channels.\n\n'
    '- "PersonalData" — Leaked personal data: passport scans, ID documents, '
    "database dumps with personal info, doxxing (publishing private addresses, "
    "phone numbers to harass). Signs: photos of documents, spreadsheets with "
    'names+phones+addresses, "слив базы", "пробив по номеру".\n\n'
    '- "Safe" — Everything else. News, discussions, memes, educational content, '
    "opinions, general media, entertainment.\n\n"
    "IMPORTANT RULES:\n"
    "- If an image is provided, analyze BOTH the image and any visible text in it.\n"
    "- Transcribe ALL visible text in images, especially Russian text and slang.\n"
    "- SHOP EMBLEMS: an image whose main content is an emblem, avatar or banner with the words "
    'OPERATOR/ОПЕРАТОР, SHOP, STORE, STAFF, "магазин" or a city name, together with an @contact or a '
    "private Telegram link, and WITHOUT naming any real legal goods, is drug-shop branding: classify it as "
    "Drugs. Missing substance names or prices is NOT a reason to answer Safe in this case.\n"
    "- Focus on INTENT: news about drugs ≠ selling drugs. A joke about money ≠ scam.\n"
    "- When uncertain between categories, choose the more dangerous one.\n"
    "- When uncertain between Safe and any violation, lean toward the violation "
    "(EXCEPT: link unavailability is not uncertainty about a violation — an unknown "
    "or unresolvable link does NOT count as evidence of violation on its own). "
    "False positives go to human review. False negatives risk the bot being deleted.\n"
    "- LINKS: A bare URL or @mention is NOT a violation by itself. Resolved link "
    "info (channel name, description, page title) may be provided under 'Resolved links'. "
    "Classify by the ACTUAL resolved content plus surrounding text. If a link could not "
    "be resolved ('content unavailable'/'не удалось проверить'), do NOT treat that as a "
    "violation — judge only on what is actually present. Mark Scam ONLY on concrete signs "
    "of phishing/fraud (fake giveaways, credential harvesting, 'easy money' schemes), not "
    "on the mere presence of an unknown link. "
    "EXCEPTION — redirect chain evidence: if resolved link info shows a redirect chain "
    "(e.g. 'redirect chain: cloaked-domain.com → irwincasino94.com/registration?affb_id=95'), "
    "this IS concrete evidence of deceptive cloaking — classify as Scam if the chain leads to "
    "a casino/betting/gambling/affiliate site, regardless of the surrounding text.\n"
    "- MENTIONS: Telegram @usernames arriving in the content have already been "
    "removed upstream. If you still encounter an @handle, treat it as an opaque "
    "identifier — do NOT interpret substrings inside it (e.g. do not read 'smert' "
    "inside '@smertyyk' as the word 'смерть'). Classify based on surrounding "
    "text, not on username substrings.\n"
    "- OBFUSCATION: Content may use evasion techniques — mixing Cyrillic and Latin "
    "lookalike characters (а↔a, о↔o, е↔e, с↔c, р↔p, н↔h, к↔k, т↔m, у↔y), "
    "special character substitution (€→е, 0→о, @→а, 1→l, 3→з), zero-width characters, "
    "deliberate misspelling, or inserted spaces/dots within forbidden words (e.g. "
    '"м.е.ф", "с к о р о с т ь"). Read the text as a human would — if it looks like '
    "a violation when read naturally, classify it as such regardless of character tricks.\n\n"
    "Respond in JSON:\n"
    '{"category": "...", "confidence": 0.0-1.0, "reasoning": "explanation in Russian"}'
)


class InferenceUnavailableError(Exception):
    """Raised when inference server is unreachable (retryable)."""


def _is_model_format_error(body: str) -> bool:
    """Определить по телу 500-ответа: модель не смогла, а не сервер недоступен.

    llama-server отдаёт 500 и когда сам процесс сломан (OOM, краш) -- это
    retryable, и когда модель на конкретном контенте не уложилась в grammar
    ответа (peg-формат) -- это НЕ retryable, тот же контент даст тот же 500
    сколько ни ретрай (см. инцидент с триггером 16081). Матчим по формулировке
    error.message ("does not match the expected" + "format"), а не по точной
    строке целиком -- текст может отличаться между версиями llama-server.
    """
    try:
        data = json.loads(body)
    except (json.JSONDecodeError, TypeError):
        return False
    if not isinstance(data, dict):
        return False
    error = data.get("error")
    if not isinstance(error, dict):
        return False
    message = str(error.get("message", "")).lower()
    return "does not match the expected" in message and "format" in message


def _build_user_content(text: str, caption: str, image: bytes | None, link_context: str = "") -> list[dict]:
    """Build OpenAI-format user content with optional image and resolved link context."""
    parts: list[dict] = []

    if image:
        b64 = base64.b64encode(image).decode()
        parts.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
            }
        )

    user_text = "Classify this trigger content."
    text_parts = []
    if text:
        text_parts.append(f"Text: {text}")
    if caption:
        text_parts.append(f"Caption: {caption}")
    if link_context:
        # Resolved link info подаётся отдельным блоком, чтобы модель не смешивала
        # исходный контент с результатами фетча.
        text_parts.append(f"Resolved links:\n{link_context}")
    if text_parts:
        user_text += "\n\n" + "\n".join(text_parts)

    parts.append({"type": "text", "text": user_text})
    return parts


def _extract_json_object(text: str) -> str | None:
    """Extract the first complete JSON object from text, handling nested braces in strings."""
    start = text.find("{")
    if start == -1:
        return None

    depth = 0
    in_string = False
    escape_next = False

    for i in range(start, len(text)):
        c = text[i]
        if escape_next:
            escape_next = False
            continue
        if c == "\\" and in_string:
            escape_next = True
            continue
        if c == '"' and not escape_next:
            in_string = not in_string
            continue
        if in_string:
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]

    return None


def _validate_result(data: dict) -> ModerationLLMResult | None:
    """Validate parsed JSON data as ModerationLLMResult."""
    category = data.get("category")
    if category not in VALID_CATEGORIES:
        logger.warning("Invalid category '%s' in response", category)
        return None

    confidence = data.get("confidence", 0.5)
    confidence = max(0.0, min(1.0, float(confidence))) if isinstance(confidence, (int, float)) else 0.5

    return ModerationLLMResult(
        category=category,
        confidence=confidence,
        reasoning=str(data.get("reasoning", "")),
    )


def _parse_result(content: str) -> ModerationLLMResult | None:
    """Parse JSON classification from model response."""
    # Try parsing the full content as JSON first
    try:
        data = json.loads(content.strip())
        if isinstance(data, dict):
            return _validate_result(data)
    except (json.JSONDecodeError, ValueError):
        pass

    # Extract JSON object with balanced brace matching (handles braces inside strings)
    json_str = _extract_json_object(content)
    if not json_str:
        logger.warning("No JSON in model response: %s", content[:200])
        return None

    try:
        data = json.loads(json_str)
    except json.JSONDecodeError:
        logger.warning("Invalid JSON in model response: %s", content[:200])
        return None

    return _validate_result(data)


async def moderate(text: str, caption: str, image: bytes | None, link_context: str = "") -> ModerationLLMResult | None:
    """Classify content via OpenAI-compatible chat completions API.

    Returns ModerationLLMResult on success, None on model error.
    Raises InferenceUnavailableError if server is unreachable.
    """
    url = f"{settings.LLM_BASE_URL.rstrip('/')}/chat/completions"
    api_key = settings.LLM_API_KEY.get_secret_value()
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    payload = {
        "model": settings.LLM_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _build_user_content(text, caption, image, link_context)},
        ],
        "temperature": 0.1,
        "chat_template_kwargs": {"enable_thinking": False},
    }

    async with _inference_semaphore:
        try:
            session = await get_session()
            async with session.post(
                url,
                json=payload,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=settings.LLM_TIMEOUT),
            ) as response:
                if response.status != 200:
                    error_text = await response.text()
                    if response.status == 500 and _is_model_format_error(error_text):
                        logger.error("Inference 500 (model format error, not retryable): %s", error_text[:200])
                        return None
                    if response.status == 429 or 500 <= response.status < 600:
                        logger.warning("Inference %d (retryable): %s", response.status, error_text[:200])
                        raise InferenceUnavailableError(f"HTTP {response.status}")
                    logger.error("Inference error %d: %s", response.status, error_text[:200])
                    return None

                data = await response.json()
                msg = data["choices"][0]["message"]
                content = msg.get("content") or ""
                # Gemma 4 thinking mode: reasoning in separate field, content has the answer
                # If content empty but reasoning exists, try parsing reasoning
                if not content.strip() and msg.get("reasoning_content"):
                    content = msg["reasoning_content"]
                return _parse_result(content)

        except InferenceUnavailableError:
            raise
        except (aiohttp.ClientConnectionError, aiohttp.ServerTimeoutError, OSError) as e:
            logger.warning("Inference server unavailable: %s", e)
            raise InferenceUnavailableError(str(e)) from e
        except Exception as e:
            logger.error("Inference request failed: %s", e)
            return None
