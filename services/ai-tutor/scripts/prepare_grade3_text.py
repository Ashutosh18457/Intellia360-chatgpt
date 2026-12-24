"""Deterministically split and clean the supplied Grade 3 Math OCR text.

Source line boundaries below were reviewed against the curriculum headings. The
extra lower-case "estimation:" line (3625) is deliberately retained in the
preceding fraction section because it is a subheading, not a separate lesson.
"""
from __future__ import annotations

import json
import re
import sys
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from app.ingestion.math_validator import validate_mathematical_content
from pypdf import PdfReader

SOURCE = ROOT / "knowledge_base/documents/grade3/mathematics/Grade3_Math_Plain.txt"
PDF = SOURCE.with_suffix(".pdf")
CURRICULUM = ROOT.parents[1] / "apps/backend/src/data/grades/grade3/curriculum.json"
OUT = ROOT / "data/prepared_curriculum/grade3_chapters"
AUDIT = OUT.parent / "grade3_ocr_audit.json"

# (one-based source line, curriculum topic title). All titles are canonical.
SECTIONS = [
 (2,"Perimeter"),(306,"Time"),(498,"Addition and subtraction up to 4-digit numbers"),
 (713,"Addition and subtraction across zeros"),(943,"Addition and subtraction of money"),
 (1087,"Addition and subtraction of related fractions"),(1202,"Angles (right angle, greater/less than right angle)"),
 (1333,"Area using square units"),(1432,"Arrays and grouping"),(1584,"Bar graphs (vertical and horizontal)"),
 (1800,"Capacity / Volume"),(2012,"Comparing and ordering numbers"),(2173,"Comparing fractions"),
 (2282,"Constructing bar graphs"),(2614,"Decimal notation for money"),(2769,"Divide 3-digit numbers by 1-digit numbers"),
 (2938,"Division as sharing and grouping"),(3049,"Division using multiplication facts"),(3196,"Division with remainders"),
 (3318,"Word problems"),(3482,"Equivalent fractions"),(3705,"Estimation"),(3867,"Expanded and standard form"),
 (3988,"Identifying angles in shapes"),(4135,"Interpreting data"),(4319,"Length"),(4612,"Meaning of fractions"),
 (4684,"Mental math strategies"),(5007,"Mass"),(5147,"Money in dollars and cents"),(5293,"Multiplication as repeated addition"),
 (5387,"Multiplication tables: 6, 7, 8, 9"),(5637,"Word problems"),(5757,"Multiplying 3-digit numbers by 1-digit numbers"),
 (5928,"Number patterns and sequences"),(6114,"Odd and even numbers"),(6230,"Ordering fractions"),
 (6366,"Parallel and perpendicular lines"),(6462,"Place value: thousands, hundreds, tens, ones"),
 (6682,"Reading and writing numbers in numerals and words"),(6876,"Reading scales"),
 (7109,"Regrouping (borrowing/carrying)"),(7209,"Simplifying fractions"),(7343,"Skip counting (2, 3, 4, 5, 10, 100)"),
 (7544,"Word problems"),
]
CHAPTER_FOR_DUPLICATE_WORD_PROBLEM = {3318: 4, 5637: 3, 7544: 2}
NOISE = re.compile(r"^(?:w{3,}|intellia\b|[\W_]*|[0-9]{1,4}|[|¦Il!.,:;_'`~^\-–—=+*/\\]{1,8})$", re.I)
MATHISH = re.compile(r"(?:\d\s*[+\-*/=<>×÷]|[+\-*/×÷]\s*\d|\b\d+(?:am|Æ¡m)\b)", re.I)

def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", s).encode("ascii","ignore").decode().lower()).strip("-")

def main() -> None:
    raw = SOURCE.read_text(encoding="utf-8").splitlines()
    curriculum = json.loads(CURRICULUM.read_text(encoding="utf-8"))
    topics = {t["title"]: (c["title"], t) for c in curriculum["chapters"] for t in c["topics"]}
    def norm(value: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", unicodedata.normalize("NFKD", value).encode("ascii","ignore").decode().lower())
    raw_nonempty=[(i+1,norm(s)) for i,s in enumerate(raw) if norm(s)]
    pdf_lines=[]
    for page_no,page in enumerate(PdfReader(str(PDF)).pages,1):
        for s in (page.extract_text() or "").splitlines():
            if norm(s): pdf_lines.append((page_no,norm(s)))
    page_map={}
    matcher=SequenceMatcher(None,[x[1] for x in raw_nonempty],[x[1] for x in pdf_lines],autojunk=False)
    for a,b,n in matcher.get_matching_blocks():
        for k in range(n): page_map[raw_nonempty[a+k][0]]=pdf_lines[b+k][0]
    bounds = [(line, title) for line,title in SECTIONS]
    if len({x[0] for x in bounds}) != len(bounds): raise ValueError("duplicate start line")
    if any(title not in topics for _,title in bounds): raise ValueError("non-canonical topic in section table")
    manifest=[]; sections=[]; removed=[]; suspicious=[]; all_notes=[]; validator_items=[]
    for idx,(start,title) in enumerate(bounds):
        end = bounds[idx+1][0]-1 if idx+1<len(bounds) else len(raw)
        source = raw[start-1:end]
        chapter, topic = topics[title]
        if start in CHAPTER_FOR_DUPLICATE_WORD_PROBLEM:
            chapter_number_override=CHAPTER_FOR_DUPLICATE_WORD_PROBLEM[start]
            chapter=next(c["title"] for c in curriculum["chapters"] if c["chapterNumber"]==chapter_number_override)
            topic=next(t for c in curriculum["chapters"] if c["chapterNumber"]==chapter_number_override for t in c["topics"] if t["title"]==title)
        lesson = title
        kept=[]; quarantine=[]; dropped=[]
        for off,line in enumerate(source):
            lineno=start+off; s=line.strip()
            if not s: continue
            scripts=[ch for ch in s if unicodedata.category(ch).startswith("L") and ord(ch)>0x024F]
            if scripts:
                entry={"line":lineno,"context":s[:240],"reason":"non-Latin OCR artifact"}
                if MATHISH.search(s): quarantine.append(entry)
                else: dropped.append(s[:180])
                continue
            if NOISE.fullmatch(s): dropped.append(s[:180]); continue
            if re.search(r"\b(?:teacher|facilitator|adult)\s+notes?\b",s,re.I): all_notes.append({"line":lineno,"text":s[:240]})
            if MATHISH.search(s) and re.search(r"(?:4am|24Æ¡m|\d\s*[+*/=]\s*=|=\s*=)",s,re.I):
                quarantine.append({"line":lineno,"context":s[:240],"reason":"structurally suspicious OCR math; review required"})
            else: kept.append(s)
        # Keep suspect math out of ingestion without proposing a correction.
        qlines={x["line"] for x in quarantine}
        kept=[line for n,line in enumerate(source,start) if n not in qlines and line.strip() and not NOISE.fullmatch(line.strip()) and not any(ord(ch)>0x024F and unicodedata.category(ch).startswith("L") for ch in line)]
        start_page=page_map.get(start)
        checked=validate_mathematical_content(text="\n".join(kept),grade="grade3",lesson_number=idx+1,lesson_title=title,page_number=start_page or 1)
        for item in checked:
            context_norm=norm(item.surrounding_context)
            expression_norm=norm(item.expression)
            source_line=next((n for n in range(start,end+1) if (expression_norm and expression_norm in norm(raw[n-1])) or (context_norm and context_norm in norm(raw[n-1]))),None)
            if source_line is None:
                candidates=[(SequenceMatcher(None,context_norm,norm(raw[n-1])).ratio(),n) for n in range(start,end+1) if norm(raw[n-1])]
                if candidates:
                    score,candidate=max(candidates)
                    if score>=0.55: source_line=candidate
            entry={**item.model_dump(mode="json"),"source_line":source_line,"source_pdf_page":page_map.get(source_line,start_page) if source_line else start_page}
            validator_items.append(entry)
            if item.status in {"invalid","missing_operand","ambiguous"} and source_line is not None:
                reason=f"math_validator:{item.status}:{item.category}"
                if source_line not in qlines:
                    qlines.add(source_line)
                    quarantine.append({"line":source_line,"pdf_page":page_map.get(source_line,start_page),"context":raw[source_line-1].strip()[:240],"reason":reason,"validator_details":item.details})
        kept=[line for n,line in enumerate(source,start) if n not in qlines and line.strip() and not NOISE.fullmatch(line.strip()) and not any(ord(ch)>0x024F and unicodedata.category(ch).startswith("L") for ch in line)]
        chapter_number = int(re.search(r"Chapter (\d+)", chapter).group(1))
        docid=f"grade3-math-ch{chapter_number:02d}-{slug(title)}"
        text=f"# {chapter}\n## {lesson}\n### {title}\n\n"+"\n".join(kept).strip()+"\n"
        path=OUT/(docid+".md"); path.write_text(text,encoding="utf-8",newline="\n")
        manifest.append({"file_path":path.name,"metadata":{"document_id":docid,"document_title":f"Grade 3 Mathematics — {title}","grade":"grade3","subject":"math","chapter":chapter,"lesson":lesson,"topic":title,"dataset_tier":"development"},"page_overrides":[]})
        end_page=page_map.get(end)
        if end_page is None:
            end_page=next((page_map[line] for line in range(end,start-1,-1) if line in page_map),start_page)
        sections.append({"start_line":start,"end_line":end,"pdf_page_start":start_page,"pdf_page_end":end_page,"chapter":chapter,"lesson":lesson,"topic":title,"file_path":path.name,"before_lines":len(source),"after_lines":len(kept),"before_characters":sum(map(len,source)),"after_characters":sum(map(len,kept)),"removed_noise_samples":dropped[:12],"quarantined_math":quarantine})
        suspicious.extend(quarantine)
    (OUT/"grade3_batch_manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    all_titles={t["title"] for c in curriculum["chapters"] for t in c["topics"] if "Test Series" not in t["title"]}
    mapped={x["topic"] for x in sections}
    chapter_summaries=[]
    for chapter in dict.fromkeys(x["chapter"] for x in sections):
        group=[x for x in sections if x["chapter"]==chapter]
        chapter_summaries.append({"chapter":chapter,"documents":len(group),"before_lines":sum(x["before_lines"] for x in group),"after_lines":sum(x["after_lines"] for x in group),"before_characters":sum(x["before_characters"] for x in group),"after_characters":sum(x["after_characters"] for x in group),"quarantined_math_lines":sum(len(x["quarantined_math"]) for x in group)})
    test_series=[t["title"] for c in curriculum["chapters"] for t in c["topics"] if "Test Series" in t["title"]]
    ambiguous=[
      {"line":498,"heading":raw[497].strip(),"mapped_chapter":"Chapter 2 : Addition and Subtraction","mapped_topic":"Addition and subtraction up to 4-digit numbers","confidence":"high","basis":"The next lines explicitly say 'Mastering 4-Digit Addition & Subtraction'."},
      {"line":2012,"heading":raw[2011].strip(),"mapped_chapter":"Chapter 1 : Whole Numbers (Up to 10,000)","mapped_topic":"Comparing and ordering numbers","confidence":"high","basis":"Heading is an exact title variant with a trailing '(2)' suffix."},
      {"line":3318,"heading":raw[3317].strip(),"mapped_chapter":"Chapter 4 : Division","mapped_topic":"Word problems","confidence":"high","basis":"Heading begins 'Division'; following guide title is explicitly about division."},
      {"line":5637,"heading":raw[5636].strip(),"mapped_chapter":"Chapter 3 : Multiplication","mapped_topic":"Word problems","confidence":"high","basis":"Heading explicitly names multiplication."},
      {"line":7544,"heading":raw[7543].strip(),"mapped_chapter":"Chapter 2 : Addition and Subtraction","mapped_topic":"Word problems","confidence":"low","basis":"Generic heading; section is provisionally assigned to the remaining canonical Word problems topic. Confirm before live ingestion."},
    ]
    audit={"source":str(SOURCE.relative_to(ROOT)),"pdf_pages":len(PdfReader(str(PDF)).pages),"method":"deterministic line cleanup; no generated corrections","section_count":len(sections),"chapter_summaries":chapter_summaries,"sections":sections,"ambiguous_headings":ambiguous,"missing_topics":sorted(all_titles-mapped),"test_series_without_detected_sections":test_series,"teacher_or_facilitator_notes":all_notes,"flagged_math":suspicious,"math_validator_items":validator_items,"notes":["Test Series entries are not separate source headings and are not fabricated.","The line 3625 estimation label is treated as an internal subheading and remains in the preceding Meaning of fractions section."]}
    AUDIT.write_text(json.dumps(audit,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(f"sections={len(sections)} missing={audit['missing_topics']} flagged_math={len(suspicious)} teacher_notes={len(all_notes)}")

if __name__=="__main__": main()
