from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import html
import json
import os
import re
import smtplib
import urllib.parse
from email.message import EmailMessage
from pathlib import Path

import edge_tts
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

PROGRESS_PATH = Path("progress.json")
AUDIO_ROOT = Path("audio")
MODEL_ID = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
HEBREW_VOICE = os.getenv("HEBREW_TTS_VOICE", "he-IL-AvriNeural")


class HebrewWordStudy(BaseModel):
    hebrew: str = Field(description="Vocalized Hebrew word (with niqqud)")
    transliteration: str
    root: str = Field(description="Three-letter Hebrew root (shoresh) if applicable")
    gloss: str
    covenantal_significance: str


class LiterarySection(BaseModel):
    label: str = Field(description="e.g., Stanza A, Pivot, Inclusio, Chiasm")
    verses: str
    parallelism_or_device: str
    summary: str


class PsalmStudy(BaseModel):
    psalm_number: int
    title: str
    superscription_note: str
    literary_overview: str
    structure: list[LiterarySection]
    covenantal_themes: list[str]
    hebrew_words: list[HebrewWordStudy]
    reflection_questions: list[str]


def load_progress(path: Path) -> dict:
    if not path.exists():
        return {
            "current_psalm": 1,
            "total_psalms": 150,
            "cadence_days": 3,
            "last_study_date": None,
            "completed_psalms": [],
        }
    return json.loads(path.read_text(encoding="utf-8"))


def save_progress(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def is_due(progress: dict, today: dt.date) -> bool:
    if os.getenv("FORCE_RUN", "").lower() == "true":
        return True
    last_str = progress.get("last_study_date")
    if not last_str:
        return True
    last_date = dt.date.fromisoformat(last_str)
    cadence = int(progress.get("cadence_days", 3))
    return (today - last_date).days >= cadence


def strip_cantillation(text: str) -> str:
    # Keep vowel points (niqqud, U+0591-U+05C7 range adjustments) while dropping cantillation marks if needed.
    return re.sub(r"[\u0591-\u05AF\u05BD\u05BF\u05C0\u05C3\u05C6\u05C7]", "", text).strip()


def audio_rel_path(psalm_number: int, hebrew_word: str) -> Path:
    digest = hashlib.sha256(hebrew_word.encode("utf-8")).hexdigest()[:12]
    return AUDIO_ROOT / f"psalm-{psalm_number:03d}" / f"{digest}.mp3"


async def _synth_mp3(text: str, out_path: Path, voice: str) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    communicate = edge_tts.Communicate(text=text, voice=voice, rate="-10%")
    await communicate.save(str(out_path))


def generate_hebrew_audio(psalm_number: int, words: list[HebrewWordStudy]) -> dict[str, str]:
    """Generates MP3s for each Hebrew word and returns {hebrew_word: public_url_or_fallback}."""
    base_url = os.getenv("AUDIO_BASE_URL", "").rstrip("/")
    mapping: dict[str, str] = {}

    for w in words:
        rel_path = audio_rel_path(psalm_number, w.hebrew)
        spoken_text = strip_cantillation(w.hebrew) or w.hebrew

        if not rel_path.exists():
            try:
                asyncio.run(_synth_mp3(spoken_text, rel_path, HEBREW_VOICE))
            except Exception as exc:
                print(f"Warning: TTS failed for '{w.hebrew}' ({exc}); falling back to lexicon URL.")
                q = urllib.parse.quote(w.hebrew)
                mapping[w.hebrew] = f"https://www.pealim.com/search/?q={q}"
                continue

        if base_url:
            mapping[w.hebrew] = f"{base_url}/{rel_path.as_posix()}"
        else:
            q = urllib.parse.quote(w.hebrew)
            mapping[w.hebrew] = f"https://www.pealim.com/search/?q={q}"

    return mapping


def generate_psalm_study(psalm_number: int) -> PsalmStudy:
    client = genai.Client()
    prompt = (
        f"Create a rigorous theological and literary study of Psalm {psalm_number}. "
        "Emphasize covenantal theology (chesed, torah, kingship, Zion, remnant, oath), "
        "and map the internal literary design (parallelism, chiasm, inclusio, refrains, acrostic). "
        "Include 4 to 6 foundational Hebrew words with niqqud, transliteration, root, and covenantal nuance."
    )
    response = client.models.generate_content(
        model=MODEL_ID,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=PsalmStudy,
            temperature=0.4,
        ),
    )
    if not response.text:
        raise RuntimeError("Gemini returned an empty study response.")
    return PsalmStudy.model_validate_json(response.text)


def render_html(study: PsalmStudy, audio_urls: dict[str, str]) -> str:
    structure_rows = "\n".join(
        f"<tr>"
        f"<td style='padding:8px;border:1px solid #ddd;'><strong>{html.escape(s.label)}</strong><br><small>{html.escape(s.verses)}</small></td>"
        f"<td style='padding:8px;border:1px solid #ddd;'>{html.escape(s.parallelism_or_device)}</td>"
        f"<td style='padding:8px;border:1px solid #ddd;'>{html.escape(s.summary)}</td>"
        f"</tr>"
        for s in study.structure
    )

    hebrew_cards = []
    for w in study.hebrew_words:
        url = audio_urls.get(w.hebrew) or f"https://www.pealim.com/search/?q={urllib.parse.quote(w.hebrew)}"
        is_mp3 = url.lower().endswith(".mp3")
        badge_text = "🔊 Play MP3" if is_mp3 else "🔎 Lookup"
        hebrew_cards.append(
            f"<div style='border:1px solid #e2e8f0;border-radius:8px;padding:12px;margin-bottom:10px;'>"
            f"<div style='font-size:20px;margin-bottom:4px;'>"
            f"<a href='{html.escape(url)}' target='_blank' rel='noopener' "
            f"style='text-decoration:none;color:#0f172a;font-weight:700;' dir='rtl'>{html.escape(w.hebrew)}</a> "
            f"<a href='{html.escape(url)}' target='_blank' rel='noopener' "
            f"style='font-size:12px;background:#eef2ff;color:#3730a3;padding:2px 8px;border-radius:999px;text-decoration:none;'>{badge_text}</a>"
            f"</div>"
            f"<div style='font-size:13px;color:#475569;'><em>{html.escape(w.transliteration)}</em> · Root: <code>{html.escape(w.root)}</code> · Gloss: <strong>{html.escape(w.gloss)}</strong></div>"
            f"<p style='margin:6px 0 0;font-size:14px;'>{html.escape(w.covenantal_significance)}</p>"
            f"</div>"
        )

    themes_html = "".join(f"<li>{html.escape(t)}</li>" for t in study.covenantal_themes)
    questions_html = "".join(f"<li>{html.escape(q)}</li>" for q in study.reflection_questions)

    return f"""<!doctype html>
<html>
<body style="font-family:Georgia,serif;color:#1e293b;max-width:720px;margin:0 auto;padding:20px;">
  <h1 style="margin-bottom:4px;">Psalm {study.psalm_number}: {html.escape(study.title)}</h1>
  <p style="color:#64748b;margin-top:0;"><em>{html.escape(study.superscription_note)}</em></p>

  <h2>Literary Design &amp; Structure</h2>
  <p>{html.escape(study.literary_overview)}</p>
  <table style="width:100%;border-collapse:collapse;margin:12px 0 20px;font-size:14px;">
    <thead>
      <tr style="background:#f8fafc;text-align:left;">
        <th style="padding:8px;border:1px solid #ddd;">Unit</th>
        <th style="padding:8px;border:1px solid #ddd;">Device</th>
        <th style="padding:8px;border:1px solid #ddd;">Movement</th>
      </tr>
    </thead>
    <tbody>{structure_rows}</tbody>
  </table>

  <h2>Foundational Hebrew Words</h2>
  {''.join(hebrew_cards)}

  <h2>Covenantal &amp; Theological Themes</h2>
  <ul>{themes_html}</ul>

  <h2>Reflection &amp; Recall</h2>
  <ol>{questions_html}</ol>
</body>
</html>"""


def send_email(subject: str, html_body: str, plain_fallback: str) -> None:
    host = os.environ["SMTP_HOST"]
    port = int(os.getenv("SMTP_PORT", "587"))
    user = os.environ["SMTP_USER"]
    password = os.environ["SMTP_PASS"]
    to_email = os.environ["TO_EMAIL"]

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = to_email
    msg.set_content(plain_fallback)
    msg.add_alternative(html_body, subtype="html")

    with smtplib.SMTP(host, port, timeout=30) as server:
        server.starttls()
        server.login(user, password)
        server.send_message(msg)


def main() -> None:
    today = dt.date.today()
    progress = load_progress(PROGRESS_PATH)

    if not is_due(progress, today):
        print(f"Not due yet (last_study_date={progress.get('last_study_date')}, cadence={progress.get('cadence_days', 3)}d).")
        return

    psalm_num = int(progress["current_psalm"])
    total = int(progress.get("total_psalms", 150))
    if psalm_num > total:
        print("All 150 Psalms completed.")
        return

    study = generate_psalm_study(psalm_num)
    audio_urls = generate_hebrew_audio(psalm_num, study.hebrew_words)
    html_body = render_html(study, audio_urls)
    plain_fallback = (
        f"Psalm {study.psalm_number}: {study.title}\n\n"
        f"{study.literary_overview}\n\n"
        "Covenantal Themes:\n- " + "\n- ".join(study.covenantal_themes)
    )

    send_email(
        subject=f"Psalm {study.psalm_number} Study — {study.title}",
        html_body=html_body,
        plain_fallback=plain_fallback,
    )

    completed = set(progress.get("completed_psalms", []))
    completed.add(psalm_num)
    progress["completed_psalms"] = sorted(completed)
    progress["current_psalm"] = psalm_num + 1
    progress["last_study_date"] = today.isoformat()
    save_progress(PROGRESS_PATH, progress)
    print(f"Sent Psalm {psalm_num} with audio links and updated progress.json.")


if __name__ == "__main__":
    main()