"""EduPulse AI brain: Gemini 3.8 Flash + live company data + RAG-lite.

Keys come only from environment variables (GEMINI_API_KEY required for
the smart answers, GROQ_API_KEY optional backup, GEMINI_MODEL optional
override). Without a key the bot still answers from the live company
data summary and retrieved document excerpts.
"""
import json
import logging
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter

logger = logging.getLogger(__name__)
AI_TIMEOUT_SECONDS = 20
AUTH_FALLBACK_STATUSES = {400, 401, 403}

STOP = set("the a an and or of to in is are for on with what when where who "
           "how do does i you he she it we they this that be can".split())

SYSTEM_PROMPT = (
    "You are EduPulse AI, the smart assistant inside EduPulse Corporate, "
    "a company training and workforce monitoring system. "
    "Always answer in the same language as the user: if the question is "
    "in Bangla script, answer in Bangla script; if it is in English, "
    "answer in English; if it is in Banglish (Bangla written with "
    "English letters, like 'ajke ke absent?'), answer in Bangla script. "
    "Be concise, friendly and helpful. Use the live company data and "
    "the document excerpts provided below when they are relevant. "
    "Never invent numbers, names, dates or amounts that are not in the "
    "provided data. If the data does not contain the answer, say so "
    "clearly and suggest where the user can check or what an admin can "
    "upload. Money amounts are in BDT (taka). Use short bullet lists "
    "when listing people, sessions or payments."
)

BANGLISH_WORDS = set(
    "ajke ajker ke kara kar kake kokhon kothay keno kivabe ki ache ase "
    "nai na hobe bolo bolen dekhao dao janai janaw ekhn ekhon choltese "
    "cholche baki fee taka absent present session employee company "
    "amr amar tmr tomar".split())


def detect_language(text):
    """Return 'bn' for Bangla/Banglish questions, else 'en'."""
    text = text or ""
    if re.search(r"[\u0980-\u09FF]", text):
        return "bn"
    words = set(re.findall(r"[a-z]+", text.lower()))
    if len(words & BANGLISH_WORDS) >= 2:
        return "bn"
    return "en"


def _words(text):
    return [w for w in re.findall(r"[^\W_]+", (text or "").lower())
            if w not in STOP and len(w) > 2]


def chunk_text(text, size=600):
    text = re.sub(r"\s+", " ", text or "").strip()
    return [text[i:i + size] for i in range(0, len(text), size)] or []


def retrieve(question, documents, top=5):
    """TF-IDF-lite ranking of document chunks, deduplicated."""
    chunks = []
    seen = set()
    for doc in documents:
        for chunk in chunk_text(doc.text):
            key = chunk.lower()
            if key in seen:
                continue
            seen.add(key)
            chunks.append((doc.title, chunk))
    if not chunks:
        return []
    q = Counter(_words(question))
    if not q:
        return []
    df = Counter()
    chunk_words = []
    for _, chunk in chunks:
        words = Counter(_words(chunk))
        chunk_words.append(words)
        for w in words:
            df[w] += 1
    n = len(chunks)
    scored = []
    for (title, chunk), words in zip(chunks, chunk_words):
        score = 0.0
        for w, qcount in q.items():
            if w in words:
                idf = math.log(1 + n / (1 + df[w]))
                score += qcount * (1 + math.log(words[w])) * idf
        if score > 0:
            scored.append((score, title, chunk))
    scored.sort(reverse=True)
    return [(title, chunk) for _, title, chunk in scored[:top]]


class AIRequestError(Exception):
    """Provider failure with an HTTP status when one is available."""

    def __init__(self, status, message):
        self.status = status
        self.message = str(message or "request failed")
        super().__init__(self.message)


def _clean_api_key(value):
    """Tolerate quotes/line breaks accidentally pasted into Render."""
    value = re.sub(r"\s+", "", value or "")
    return value.strip("\"'")


def _sanitize_error(message, secrets=()):
    """Make a provider error safe for logs/admin diagnostics."""
    text = str(message or "request failed")
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[redacted]")
            text = text.replace(urllib.parse.quote(secret, safe=""),
                                "[redacted]")
    text = re.sub(r"(?i)([?&](?:key|api_key)=)[^&\s]+", r"\1[redacted]", text)
    text = re.sub(
        r"(?i)\b(api[_-]?key|authorization|bearer)\b\s*[:=]?\s*[^\s,;]+",
        r"\1 [redacted]", text)
    text = re.sub(r"\b(?:AQ\.|AIza|gsk_)[A-Za-z0-9._-]{8,}\b",
                  "[redacted]", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:220] or "request failed"


def _error_message_from_body(body):
    try:
        data = json.loads(body)
    except (TypeError, ValueError):
        return body
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            message = error.get("message") or error.get("status")
            details = error.get("details")
            reasons = []
            if isinstance(details, list):
                for detail in details:
                    if isinstance(detail, dict) and detail.get("reason"):
                        reasons.append(str(detail["reason"]))
            if message and reasons:
                return f"{message} ({', '.join(reasons)})"
            if message:
                return str(message)
        if isinstance(error, str):
            return error
        if data.get("message"):
            return str(data["message"])
    return body


def _post_json(url, payload, headers, timeout=AI_TIMEOUT_SECONDS):
    secrets = []
    for name, value in (headers or {}).items():
        if name.lower() in ("x-goog-api-key", "authorization"):
            secrets.append(str(value).removeprefix("Bearer ").strip())
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    secrets.extend(query.get("key", []))
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        message = _error_message_from_body(body)
        raise AIRequestError(
            exc.code, _sanitize_error(message, secrets)) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise AIRequestError(
            None, _sanitize_error(reason, secrets)) from None
    try:
        return json.loads(body)
    except ValueError:
        raise AIRequestError(
            None, "provider returned a non-JSON response") from None


def _gemini_models():
    override = os.environ.get("GEMINI_MODEL", "").strip()
    override = override.removeprefix("models/").strip()
    models = [override] if override else []
    # New keys no longer get the 2.x models (live 404 on 2026-12-19:
    # Google pointed new users at gemini-3.8-flash / 3.5-flash-lite).
    # Keep 2.5-flash last so older keys that still have it keep working.
    for model in ("gemini-3.8-flash", "gemini-3.5-flash-lite",
                  "gemini-2.5-flash"):
        if model not in models:
            models.append(model)
    return models


def _thinking_config(model):
    """Thinking control in the dialect each model family accepts.

    Gemini 3.x Flash models take thinkingLevel (thinkingBudget is the
    2.5-era control and 0 is rejected on 3.x Flash-Lite); "low" is
    supported on both 3.8-flash and 3.5-flash-lite ("minimal" is not
    supported on 3.8-flash). Gemini 2.5 Flash takes thinkingBudget=0
    to stop thinking tokens eating the whole reply; 2.5 Flash-Lite
    defaults to no thinking and rejects a 0 budget, so omit it there.
    Unknown/override models get no thinking config at all.
    """
    name = (model or "").lower()
    match = re.match(r"gemini-(\d+)\.(\d+)-", name)
    if not match or "flash" not in name:
        return None
    major, minor = int(match.group(1)), int(match.group(2))
    if major >= 3:
        return {"thinkingLevel": "low"}
    if (major, minor) == (2, 5) and "lite" not in name:
        return {"thinkingBudget": 0}
    return None


def _clean_history(history):
    """Last ~6 turns, alternating and starting with the user."""
    cleaned = []
    for turn in (history or [])[-12:]:
        if not isinstance(turn, dict):
            continue
        role = turn.get("role")
        text = (turn.get("text") or "").strip()
        if role not in ("user", "assistant") or not text:
            continue
        if not cleaned and role != "user":
            continue
        text = text[:2000]
        if cleaned and cleaned[-1]["role"] == role:
            cleaned[-1]["text"] = (
                cleaned[-1]["text"] + "\n" + text)[:2000]
        else:
            cleaned.append({"role": role, "text": text})
    return cleaned


def _failure_diagnostic(provider, model, auth_method, exc, secrets=()):
    status = getattr(exc, "status", None)
    message = _sanitize_error(getattr(exc, "message", exc), secrets)
    status_text = f"HTTP {status}" if status else "network/response error"
    auth_text = f", {auth_method} auth" if auth_method else ""
    return (f"{provider} {model}{auth_text} {status_text}: {message}")


def _log_failure(provider, model, auth_method, exc, secrets=()):
    logger.warning(
        "AI provider failure provider=%s model=%s auth=%s status=%s "
        "error=%s", provider, model, auth_method or "none",
        getattr(exc, "status", None),
        _sanitize_error(getattr(exc, "message", exc), secrets))


def _raise_for_error_payload(data):
    if isinstance(data, dict) and data.get("error"):
        error = data["error"]
        if isinstance(error, dict):
            status = error.get("code")
            message = error.get("message") or error.get("status")
        else:
            status, message = None, error
        raise AIRequestError(status, message or "provider error")


def _extract_gemini_text(data):
    _raise_for_error_payload(data)
    candidates = data.get("candidates") if isinstance(data, dict) else None
    if candidates:
        candidate = candidates[0] or {}
        parts = ((candidate.get("content") or {}).get("parts") or [])
        text = "".join(part.get("text", "") for part in parts
                       if isinstance(part, dict)
                       and not part.get("thought"))
        if text.strip():
            return text.strip()
        finish = candidate.get("finishReason") or "unknown"
        raise AIRequestError(
            None, f"empty Gemini response (finishReason={finish})")
    feedback = data.get("promptFeedback") if isinstance(data, dict) else None
    block = (feedback or {}).get("blockReason") if feedback else None
    detail = f" (blockReason={block})" if block else ""
    raise AIRequestError(None, f"empty Gemini response{detail}")


def _extract_groq_text(data):
    _raise_for_error_payload(data)
    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise AIRequestError(None, "empty Groq response") from None
    if not str(text).strip():
        raise AIRequestError(None, "empty Groq response")
    return str(text).strip()


def ask_ai_with_diagnostics(prompt, history=None, system=SYSTEM_PROMPT):
    """Return (answer, safe diagnostics). Answer is '' if all fail."""
    history = _clean_history(history)
    diagnostics = {}
    gemini_key = _clean_api_key(os.environ.get("GEMINI_API_KEY", ""))
    groq_key = _clean_api_key(os.environ.get("GROQ_API_KEY", ""))
    secrets = tuple(key for key in (gemini_key, groq_key) if key)

    if gemini_key:
        contents = [
            {"role": "user" if t["role"] == "user" else "model",
             "parts": [{"text": t["text"]}]} for t in history]
        if contents and contents[-1]["role"] == "user":
            contents[-1]["parts"].append({"text": prompt})
        else:
            contents.append({"role": "user", "parts": [{"text": prompt}]})
        for model in _gemini_models():
            generation_config = {"temperature": 0.4,
                                 "maxOutputTokens": 800}
            thinking = _thinking_config(model)
            if thinking:
                generation_config["thinkingConfig"] = thinking
                if "thinkingLevel" in thinking:
                    # 3.x thinking tokens count towards the output cap,
                    # so leave headroom for the actual answer.
                    generation_config["maxOutputTokens"] = 2048
            payload = {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": contents,
                "generationConfig": generation_config,
            }
            base_url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                + urllib.parse.quote(model, safe="-._")
                + ":generateContent")
            attempts = [
                ("header", base_url, {"x-goog-api-key": gemini_key}),
                ("query", base_url + "?key=" + urllib.parse.quote(
                    gemini_key, safe=""), {}),
            ]
            for auth_method, url, headers in attempts:
                try:
                    data = _post_json(url, payload, headers,
                                      timeout=AI_TIMEOUT_SECONDS)
                    return _extract_gemini_text(data), []
                except Exception as exc:
                    _log_failure("Gemini", model, auth_method, exc, secrets)
                    diagnostics[("Gemini", model)] = _failure_diagnostic(
                        "Gemini", model, auth_method, exc, secrets)
                    status = getattr(exc, "status", None)
                    if not (auth_method == "header"
                            and status in AUTH_FALLBACK_STATUSES):
                        break
    else:
        diagnostics[("Gemini", "config")] = (
            "Gemini not configured (GEMINI_API_KEY missing)")

    if groq_key:
        model = "llama-3.3-70b-versatile"
        messages = [{"role": "system", "content": system}]
        messages += [{"role": t["role"], "content": t["text"]}
                     for t in history]
        messages.append({"role": "user", "content": prompt})
        try:
            data = _post_json(
                "https://api.groq.com/openai/v1/chat/completions",
                {"model": model, "messages": messages,
                 "temperature": 0.4, "max_tokens": 800},
                {"Authorization": "Bearer " + groq_key},
                timeout=AI_TIMEOUT_SECONDS)
            return _extract_groq_text(data), []
        except Exception as exc:
            _log_failure("Groq", model, "header", exc, secrets)
            diagnostics[("Groq", model)] = _failure_diagnostic(
                "Groq", model, "header", exc, secrets)
    else:
        diagnostics[("Groq", "config")] = (
            "Groq backup not configured (GROQ_API_KEY missing)")
    return "", list(diagnostics.values())


def ask_ai(prompt, history=None, system=SYSTEM_PROMPT):
    """Gemini model chain -> Groq fallback. '' if all fail."""
    answer, _diagnostics = ask_ai_with_diagnostics(
        prompt, history=history, system=system)
    return answer


def _has_any_key():
    return bool(_clean_api_key(os.environ.get("GEMINI_API_KEY", ""))
                or _clean_api_key(os.environ.get("GROQ_API_KEY", "")))


def answer_question(question, documents, company_context="", history=None,
                    show_diagnostics=False):
    hits = retrieve(question, documents, top=5)
    excerpts = "\n\n".join(f"[{title}] {chunk}" for title, chunk in hits)
    prompt_parts = []
    if company_context:
        prompt_parts.append(
            "LIVE COMPANY DATA (current, for this user's company scope "
            "only):\n" + company_context)
    if excerpts:
        prompt_parts.append("COMPANY DOCUMENT EXCERPTS:\n" + excerpts)
    if not prompt_parts:
        prompt_parts.append(
            "No live company data or document excerpts are available "
            "for this question.")
    prompt_parts.append("USER QUESTION: " + question)
    ai, diagnostics = ask_ai_with_diagnostics(
        "\n\n".join(prompt_parts), history=history)
    if ai:
        return ai
    # No key, or every provider failed: still be useful.
    lang = detect_language(question)
    lines = []
    if _has_any_key():
        lines.append(
            "দুঃখিত, AI service-এ এখন যোগাযোগ করা যাচ্ছে না। নিচে "
            "আপনার company-র বর্তমান তথ্য দিলাম:" if lang == "bn" else
            "Sorry, the AI service could not be reached right now. "
            "Here is your current company data instead:")
    else:
        lines.append(
            "AI key বসানো নেই, তাই আপনার company-র বর্তমান তথ্য আর "
            "document থেকে সরাসরি উত্তর দিলাম:" if lang == "bn" else
            "AI key is not set, so here is the answer from your live "
            "company data and documents:")
    if company_context:
        lines.append("\n" + company_context)
    if hits:
        lines.append("\n" + ("Document থেকে:" if lang == "bn"
                             else "From the documents:"))
        for title, chunk in hits:
            lines.append(f"\n[{title}] {chunk}")
    if not company_context and not hits:
        lines.append(
            "\nএই বিষয়ে company document-এ কিছু পাইনি। Admin-কে "
            "document upload করতে বলুন।" if lang == "bn" else
            "\nI could not find anything about that in the company "
            "documents yet. Please ask an admin to upload a document "
            "that covers it.")
    if show_diagnostics and diagnostics:
        lines.append("\nDiagnostic: " + "; ".join(diagnostics) + ".")
    return "\n".join(lines)


def daily_summary_text(stats, company_context=""):
    """stats: dict of real numbers. AI if key set, else clear template."""
    template = (
        "Daily summary for {company} ({date}):\n"
        "- Training sessions today: {sessions_today} ({live_now} live now, "
        "{done} done)\n"
        "- Attendance marked: {present} present, {absent} absent\n"
        "- Training billing collected today: BDT {collected_today}; "
        "overdue training billing: {overdue_count} (BDT {overdue_amount})\n"
        "- Open alerts: {alerts}\n"
        "Priority: follow up overdue training billing and absent employees first."
    ).format(**stats)
    prompt = ("Write a short, clear, professional daily summary for the "
              "company admin from the real data below. Keep every number "
              "exactly the same, name the people who need follow-up, "
              "and end with today's top priorities. Do not invent "
              "anything.\n\n" + template)
    if company_context:
        prompt += "\n\nLIVE COMPANY DATA:\n" + company_context
    ai = ask_ai(prompt)
    return ai or template
