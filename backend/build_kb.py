#!/usr/bin/env python3
"""
Builds a fast, page-accurate offline index of:
1. mathematics-textbook-library skill notes (SKILL.md, topics.md, editions.md, EIT Ch 1, 2, 3, 5 + related CO/ITP chapters)
2. Cover & Thomas, Elements of Information Theory, 2nd Ed. (Ch 1, 2, 3, 5: print pp. 1-70, 103-158 / PDF pp. 27-96, 129-184)
3. Chinese translation & errata (if matching pages/sections exist)
4. Course handouts/slides in /Users/Admin/Documents/信息论/ (chapter1.pdf, chapter2_1.pdf, chapter2_2.pdf, chapter3.pdf)
"""

import json
import os
from pathlib import Path
import fitz  # PyMuPDF

PROJECT_ROOT = Path("/Users/Admin/.gemini/antigravity/scratch/eit-classroom-assistant")
KB_OUT = PROJECT_ROOT / "backend" / "data" / "kb_index.json"

SKILL_DIR = Path("/Users/Admin/.gemini/config/skills/mathematics-textbook-library")
EIT_EN_PDF = Path("/Users/Admin/Documents/信息论/Elements.of.Information.Theory.2nd.pdf")
EIT_ZH_PDF = Path("/Users/Admin/Downloads/信息论基础中文.pdf")
EIT_ERRATA_PDF = Path("/Users/Admin/Downloads/信息论基础勘误.pdf")
SLIDES_DIR = Path("/Users/Admin/Documents/信息论")


def load_skill_notes() -> list[dict]:
    items = []
    rel_paths = [
        "SKILL.md",
        "references/editions.md",
        "references/topics.md",
        "references/eit/index.md",
        "references/eit/chapter-01.md",
        "references/eit/chapter-02.md",
        "references/eit/chapter-03.md",
        "references/eit/chapter-04.md",
        "references/eit/chapter-05.md",
        "references/itp/index.md",
        "references/co/index.md",
    ]
    for rel in rel_paths:
        p = SKILL_DIR / rel
        if p.exists():
            items.append({
                "source": "skill",
                "id": f"skill:{rel}",
                "title": f"Skill Note: {rel}",
                "chapter": extract_chapter_from_name(rel),
                "text": p.read_text(encoding="utf-8"),
            })
    return items


def extract_chapter_from_name(name: str) -> str:
    for ch in ("01", "02", "03", "04", "05"):
        if f"chapter-{ch}" in name or f"chapter{int(ch)}" in name:
            return str(int(ch))
    return "general"


def extract_eit_english_pages() -> list[dict]:
    """
    Per editions.md: PDF page (1-based) = Print page + 26.
    Ch 1: Print 1-12   -> PDF 27-38
    Ch 2: Print 13-56  -> PDF 39-82
    Ch 3: Print 57-70  -> PDF 83-96
    Ch 5: Print 103-158 -> PDF 129-184
    """
    items = []
    if not EIT_EN_PDF.exists():
        return items
    doc = fitz.open(str(EIT_EN_PDF))
    ranges = [
        ("1", "Ch.1 Introduction and Preview", 1, 12),
        ("2", "Ch.2 Entropy, Relative Entropy, and Mutual Information", 13, 56),
        ("3", "Ch.3 Asymptotic Equipartition Property (AEP)", 57, 70),
        ("5", "Ch.5 Data Compression", 103, 158),
    ]
    for ch, ch_title, p_start, p_end in ranges:
        for print_p in range(p_start, p_end + 1):
            pdf_p = print_p + 26  # 1-based
            if 1 <= pdf_p <= len(doc):
                text = doc[pdf_p - 1].get_text("text").strip()
                if text:
                    items.append({
                        "source": "eit_en",
                        "id": f"eit_en:p{print_p}",
                        "title": f"EIT 2nd Ed. {ch_title} (印刷 p.{print_p} / PDF p.{pdf_p})",
                        "chapter": ch,
                        "print_page": print_p,
                        "pdf_page": pdf_p,
                        "text": text,
                    })
    doc.close()
    return items


def extract_slides_and_errata() -> list[dict]:
    items = []
    slide_files = [
        ("1", SLIDES_DIR / "chapter1.pdf", "课堂课件 Chapter 1"),
        ("2", SLIDES_DIR / "chapter2_1.pdf", "课堂课件 Chapter 2 (Part 1)"),
        ("2", SLIDES_DIR / "chapter2_2.pdf", "课堂课件 Chapter 2 (Part 2)"),
        ("3", SLIDES_DIR / "chapter3.pdf", "课堂课件 Chapter 3"),
    ]
    for ch, pdf_path, label in slide_files:
        if pdf_path.exists():
            doc = fitz.open(str(pdf_path))
            for idx in range(len(doc)):
                txt = doc[idx].get_text("text").strip()
                if txt:
                    items.append({
                        "source": "slides",
                        "id": f"slides:{pdf_path.stem}:p{idx+1}",
                        "title": f"{label} (PDF p.{idx+1})",
                        "chapter": ch,
                        "pdf_page": idx + 1,
                        "text": txt,
                    })
            doc.close()

    if EIT_ERRATA_PDF.exists():
        doc = fitz.open(str(EIT_ERRATA_PDF))
        for idx in range(len(doc)):
            txt = doc[idx].get_text("text").strip()
            if txt:
                items.append({
                    "source": "errata",
                    "id": f"errata:p{idx+1}",
                    "title": f"信息论基础勘误 (PDF p.{idx+1})",
                    "chapter": "general",
                    "pdf_page": idx + 1,
                    "text": txt,
                })
        doc.close()

    if EIT_ZH_PDF.exists():
        doc = fitz.open(str(EIT_ZH_PDF))
        # Check TOC or first 160 pages covering Ch 1-5
        max_pages = min(len(doc), 150)
        sample_nonempty = 0
        for idx in range(max_pages):
            txt = doc[idx].get_text("text").strip()
            if len(txt) > 40:
                sample_nonempty += 1
                items.append({
                    "source": "eit_zh",
                    "id": f"eit_zh:pdf{idx+1}",
                    "title": f"信息论基础中文版 (PDF p.{idx+1})",
                    "chapter": "general",
                    "pdf_page": idx + 1,
                    "text": txt,
                })
        doc.close()
        print(f"Chinese PDF text-layer pages extracted (first {max_pages}): {sample_nonempty}")

    return items


def main():
    KB_OUT.parent.mkdir(parents=True, exist_ok=True)
    skill_items = load_skill_notes()
    eit_en_items = extract_eit_english_pages()
    extra_items = extract_slides_and_errata()

    all_items = skill_items + eit_en_items + extra_items
    payload = {
        "meta": {
            "chapters_focus": ["1", "2", "3", "5"],
            "skill_count": len(skill_items),
            "eit_en_pages": len(eit_en_items),
            "extra_pages": len(extra_items),
            "total_chunks": len(all_items),
        },
        "chunks": all_items,
    }
    KB_OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Saved KB index:", json.dumps(payload["meta"], ensure_ascii=False))


if __name__ == "__main__":
    main()
