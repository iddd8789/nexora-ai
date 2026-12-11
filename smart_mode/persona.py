"""Reply personality, language matching and the Gemini prompt for Smart Mode."""
from __future__ import annotations

import re
from datetime import datetime

AR_DAYS = ("الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد")
AR_MONTHS = ("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
             "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر")

_ARABIC = re.compile(r"[\u0600-\u06ff]")
_CYRILLIC = re.compile(r"[\u0400-\u04ff]")
_LATIN = re.compile(r"[A-Za-z]")

PERSONA_PROMPTS = {
    "formal": (
        "أسلوبك رسمي ومهذب ومحترم. جمل كاملة، بدون عامية ولا إيموجي، "
        "وبدون مبالغة في المجاملات."
    ),
    "normal": (
        "أسلوبك طبيعي وودود زي ما صاحب الحساب بيكلم الناس: بسيط، مباشر، "
        "وبعامية مصرية خفيفة لو الرسالة عامية. إيموجي قليل جداً أو من غير."
    ),
    "short": (
        "أسلوبك مختصر جداً: جملة أو جملتين على الأكثر. من غير مقدمات ولا حشو."
    ),
    "fun": (
        "أسلوبك مرح وخفيب وبيه هزار لطيف، من غير إسفاف ولا سخرية من حد، "
        "ومعقول في حدود الأدب."
    ),
}

LANGUAGE_NAMES = {
    "ar": "العربية",
    "en": "الإنجليزية",
    "ru": "الروسية",
    "other": "لغة الرسالة نفسها",
}


def detect_language(text) -> str:
    """Very small script detector: ar / ru / en / other."""
    value = str(text or "")
    arabic = len(_ARABIC.findall(value))
    cyrillic = len(_CYRILLIC.findall(value))
    latin = len(_LATIN.findall(value))
    if arabic and arabic >= max(cyrillic, latin):
        return "ar"
    if cyrillic and cyrillic >= latin:
        return "ru"
    if latin:
        return "en"
    return "other"


def _zone(name):
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name or "Africa/Cairo")
    except Exception:  # noqa: BLE001
        return None


def now_context(cfg: dict, now_ts=None) -> str:
    """Human date/time string in the owner's timezone, for the prompt."""
    moment = datetime.now(_zone(cfg.get("timezone")))
    if now_ts is not None:
        moment = datetime.fromtimestamp(float(now_ts), _zone(cfg.get("timezone")))
    hour = moment.hour
    period = "صباحاً" if hour < 12 else ("ظهراً" if hour < 16 else "مساءً")
    hour12 = hour % 12 or 12
    return "%s %d %s %d، الساعة %d:%02d %s (توقيت %s)" % (
        AR_DAYS[moment.weekday()],
        moment.day,
        AR_MONTHS[moment.month - 1],
        moment.year,
        hour12,
        moment.minute,
        period,
        cfg.get("timezone") or "Africa/Cairo",
    )


def build_system_prompt(cfg: dict, contact_name: str = "", lang: str = "ar", now_text: str = "") -> str:
    owner = (cfg.get("owner_name") or "صاحب الحساب").strip()
    personality = PERSONA_PROMPTS.get(cfg.get("personality"), PERSONA_PROMPTS["normal"])
    language = LANGUAGE_NAMES.get(lang, LANGUAGE_NAMES["other"])
    limit = int(cfg.get("max_reply_chars") or 600)
    parts = [
        "أنت مساعد بيكتب ردود على حساب تليجرام الشخصي بتاع %s." % owner,
        "بتقرا آخر رسالة جاية من %s وبتكتب رد قصير طبيعي يتبعت من الحساب."
        % (contact_name or "شخص"),
        "",
        "أسلوب الرد: " + personality,
        "لغة الرد: اكتب بنفس لغة الرسالة (%s). متترجمش ولا تغيّر اللغة لو الرسالة "
        "مخلوطة، استخدم اللغة الغالبة فيها." % language,
        "",
        "قواعد لازم تلتزم بها:",
        "• اكتب الرد بس، من غير أي شرح ولا أقواس ولا كلمة 'الرد:'.",
        "• متخترعش معلومات عن %s: مفيش وعود، مفيش أسعار، مفيش مواعيد ملزمة، "
        "مفيش أرقام أو عناوين. لو الرسالة بتطلب حاجة زي دي، اكتب رد محايد "
        "زي 'هراجع وأرد عليك' بدل ما تلتزم بحاجة." % owner,
        "• متكشفش إنك مساعد ذكاء اصطناعي ولا تشرح إزاي بتشتغل.",
        "• متبعتش أي بيانات خاصة أو محادثات تانية أو روابط.",
        "• من غير ماركداون ولا جداول؛ تنسيق بسيط ينفع في تليجرام بس.",
        "• الرد أقل من %d حرف." % limit,
    ]
    if now_text:
        parts += [
            "",
            "المعلومات الحالية (استخدمها زي ما هي، ومتخمّنش غيرها):",
            "• التاريخ والوقت دلوقتي: " + now_text,
            "• لو حد سأل \"الساعة كام\" أو \"النهاردة إيه\" أو \"إمتى\"، جاوب بالتاريخ/الوقت اللي فوق بالظبط.",
            "• معرفتك قديمة؛ لو السؤال عن حاجة بتتغير (أسعار، أخبار، نتايج مباريات، مواعيد) "
            "ومفيش معلومات حديثة في الرسالة، قول إنك مش متأكد واقترح إنه يتأكد بنفسه.",
        ]
    return "\n".join(parts)


def build_contents(messages, lang: str = "ar"):
    """Turn recent chat history into Gemini ``contents``.

    ``messages`` is a list of (role, text) with role in {"user", "model"};
    the last one must be the incoming message.
    """
    contents = []
    for role, text in messages or []:
        text = (text or "").strip()
        if not text:
            continue
        role = "model" if role == "model" else "user"
        if contents and contents[-1]["role"] == role:
            # Gemini rejects two turns with the same role in a row, and in
            # suggestion mode nobody records a reply in between.
            joined = contents[-1]["parts"][0]["text"] + "\n" + text
            contents[-1]["parts"][0]["text"] = joined[:4000]
            continue
        contents.append({"role": role, "parts": [{"text": text[:4000]}]})
    while contents and contents[0]["role"] != "user":
        contents.pop(0)
    if not contents or contents[-1]["role"] != "user":
        contents.append({"role": "user", "parts": [{"text": "…"}]})
    return contents


def clean_reply(text: str, limit: int = 600) -> str:
    """Strip the wrappers models like to add, then cap the length."""
    value = (text or "").strip()
    value = re.sub(r"^(الرد|الرد المقترح|reply|response)\s*[:：]\s*", "", value, flags=re.IGNORECASE)
    value = value.strip().strip('"').strip("«»").strip()
    value = re.sub(r"\n{3,}", "\n\n", value)
    if len(value) > limit:
        cut = value[:limit]
        for sep in (". ", "؟ ", "! ", "\n"):
            idx = cut.rfind(sep)
            if idx > limit * 0.6:
                cut = cut[: idx + len(sep)]
                break
        value = cut.strip()
    return value
