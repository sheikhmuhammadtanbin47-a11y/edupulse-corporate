"""AI bot: pure-Python document retrieval (RAG-lite) + Gemini/Groq.

Keys come only from environment variables: GEMINI_API_KEY, GROQ_API_KEY.
Without a key the bot still answers with the retrieved excerpts.
"""
import json
import math
import os
import re
import urllib.request
from collections import Counter

STOP = set("the a an and or of to in is are for on with what when where who "
           "how do does i you he she it we they this that be can".split())


def _words(text):
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower())
            if w not in STOP and len(w) > 2]


def chunk_text(text, size=600):
    text = re.sub(r"\s+", " ", text or "").strip()
    return [text[i:i + size] for i in range(0, len(text), size)] or []


def retrieve(question, documents, top=3):
    """TF-IDF-lite ranking of document chunks for the question."""
    chunks = []
    for doc in documents:
        for chunk in chunk_text(doc.text):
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


def _post_json(url, payload, headers):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def ask_ai(prompt):
    """Gemini main, Groq fallback. Returns '' if no key / failure."""
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if gemini_key:
        try:
            data = _post_json(
                "https://generativelanguage.googleapis.com/v1beta/models/"
                "gemini-2.0-flash:generateContent",
                {"contents": [{"parts": [{"text": prompt}]}]},
                {"x-goog-api-key": gemini_key})
            text = (data["candidates"][0]["content"]["parts"][0]["text"])
            if text.strip():
                return text.strip()
        except Exception:
            pass
    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    if groq_key:
        try:
            data = _post_json(
                "https://api.groq.com/openai/v1/chat/completions",
                {"model": "llama-3.3-70b-versatile",
                 "messages": [{"role": "user", "content": prompt}]},
                {"Authorization": "Bearer " + groq_key})
            text = data["choices"][0]["message"]["content"]
            if text.strip():
                return text.strip()
        except Exception:
            pass
    return ""


def answer_question(question, documents):
    hits = retrieve(question, documents)
    if not hits:
        return ("I could not find anything about that in the company "
                "documents yet. Please ask an admin to upload a document "
                "that covers it.")
    context = "\n\n".join(f"[{title}] {chunk}" for title, chunk in hits)
    prompt = ("You are EduPulse AI, a company training and workforce monitoring assistant. Answer "
              "the question using ONLY the document excerpts below. If "
              "they do not contain the answer, say so clearly.\n\n"
              f"Excerpts:\n{context}\n\nQuestion: {question}")
    ai = ask_ai(prompt)
    if ai:
        return ai
    lines = ["AI key is not set, so here are the most relevant excerpts "
             "from the company documents:"]
    for title, chunk in hits:
        lines.append(f"\n[{title}] {chunk}")
    return "\n".join(lines)


def daily_summary_text(stats):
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
    ai = ask_ai("Rewrite this company daily summary in a short, clear, "
                "professional tone. Keep every number exactly the same. "
                "Do not invent anything.\n\n" + template)
    return ai or template
