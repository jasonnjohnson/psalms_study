from __future__ import annotations

import argparse
from pathlib import Path

import study_agent


def main() -> None:
    parser = argparse.ArgumentParser(description="Render Psalm study HTML without SMTP or state writes.")
    parser.add_argument("--psalm", type=int, help="Psalm number (defaults to progress.json current_psalm)")
    parser.add_argument("--out", type=Path, default=Path("/tmp/psalm_preview.html"))
    parser.add_argument("--skip-audio", action="store_true", help="Skip TTS calls and use lexicon links")
    args = parser.parse_args()

    progress = study_agent.load_progress(study_agent.PROGRESS_PATH)
    psalm_num = args.psalm or int(progress["current_psalm"])

    study = study_agent.generate_psalm_study(psalm_num)
    if args.skip_audio:
        audio_urls = {w.hebrew: study_agent.audio_lexicon_url(w.hebrew) for w in study.hebrew_words}
    else:
        audio_urls = study_agent.generate_hebrew_audio(psalm_num, study.hebrew_words)

    html_doc = study_agent.render_html(study, audio_urls)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(html_doc, encoding="utf-8")
    print(f"Preview written to {args.out}")


if __name__ == "__main__":
    main()