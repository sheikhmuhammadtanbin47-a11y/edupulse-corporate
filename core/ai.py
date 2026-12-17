"""EduPulse AI brain: Gemini 2.5 Flash + live company data + RAG-lite.

Keys come only from environment variables (GEMINI_API_KEY required for
the smart answers, GROQ_API_KEY optional backup, GEMINI_MODEL optional
override). Without a key the bot still answers from the live company
data summary and retrieved document excerpts.
"""
import json
import math
import os
import re
import urllib.request
from collections import Counter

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


def _post_json(url, payload, headers, timeout=30):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def _gemini_models():
    override = os.environ.get("GEMINI_MODEL", "").strip()
    models = [override] if override else []
    for model in ("gemini-2.5-flash", "gemini-2.0-flash"):
        if model not in models:
            models.append(model)
    return models


def _clean_history(history):
    """Last ~6 turns as [{'role': 'user'|'assistant', 'text': str}]."""
    cleaned = []
    for turn in (history or [])[-12:]:
        role = turn.get("role")
        text = (turn.get("text") or "").strip()
        if role in ("user", "assistant") and text:
            cleaned.append({"role": role, "text": text[:2000]})
    return cleaned


def ask_ai(prompt, history=None, system=SYSTEM_PROMPT):
    """Gemini 2.5 -> Gemini 2.0 -> Groq fallback. '' if all fail."""
    history = _clean_history(history)
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if gemini_key:
        contents = [
            {"role": "user" if t["role"] == "user" else "model",
             "parts": [{"text": t["text"]}]} for t in history]
        contents.append({"role": "user", "parts": [{"text": prompt}]})
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.4,
                                 "maxOutputTokens": 800},
        }
        for model in _gemini_models():
            try:
                data = _post_json(
                    "https://generativelanguage.googleapis.com/v1beta/"
                    f"models/{model}:generateContent",
                    payload, {"x-goog-api-key": gemini_key})
                parts = data["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts)
                if text.strip():
                    return text.strip()
            except Exception:
                continue
    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    if groq_key:
        messages = [{"role": "system", "content": system}]
        messages += [{"role": t["role"], "content": t["text"]}
                     for t in history]
        messages.append({"role": "user", "content": prompt})
        try:
            data = _post_json(
                "https://api.groq.com/openai/v1/chat/completions",
                {"model": "llama-3.3-70b-versatile",
                 "messages": messages,
                 "temperature": 0.4, "max_tokens": 800},
                {"Authorization": "Bearer " + groq_key})
            text = data["choices"][0]["message"]["content"]
            if text.strip():
                return text.strip()
        except Exception:
            pass
    return ""


def _has_any_key():
    return bool(os.environ.get("GEMINI_API_KEY", "").strip()
                or os.environ.get("GROQ_API_KEY", "").strip())


def answer_question(question, documents, company_context="", history=None):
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
    ai = ask_ai("\n\n".join(prompt_parts), history=history)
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
