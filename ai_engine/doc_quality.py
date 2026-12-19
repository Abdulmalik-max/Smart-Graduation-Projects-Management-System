import os
import re
import docx
from projects.models import DocumentQualityReport, DocumentVersion


class TemplateQualityEvaluator:
    """
        - Evaluates uploaded .docx project documentation against the Sana'a University
        - Faculty of Computer Science & IT approved graduation project template.
    """

    # Required sections derived from the college's approved template
    REQUIRED_FRONT_MATTER = [
        ("Summary / Abstract", [r"\bsummary\b", r"\babstract\b", r"ملخص"]),
        ("Authorization", [r"\bauthorization\b", r"إقرار", r"تفويض"]),
        ("Dedication", [r"\bdedication\b", r"إهداء"]),
        ("Acknowledgment", [r"\backnowledgment\b", r"\backnowledgement\b", r"شكر وتقدير"]),
        ("Supervisor Certification", [r"supervisor\s+certification", r"شهادة المشرف"]),
        ("Examiner Committee", [r"examiner\s+committee", r"لجنة المناقشة"]),
        ("Table of Contents", [r"table\s+of\s+contents", r"فهرس المحتويات"]),
    ]

    REQUIRED_CHAPTER_SECTIONS = [
        ("Chapter 1: Introduction", [r"chapter\s*1", r"introduction", r"الفصل الأول"]),
        ("1.1 Overview", [r"1\.1\s*overview", r"\boverview\b", r"نبذة\s+عامة"]),
        ("1.2 Problem Statement", [r"problem\s+statement", r"مشكلة الدراسة"]),
        ("1.3 Project Objectives", [r"project\s+objectives", r"\bobjectives\b", r"أهداف المشروع"]),
        ("1.4 Project Scope and Limitations", [r"project\s+scope", r"limitations", r"نطاق المشروع"]),
        ("1.5 Project Methodology", [r"project\s+methodology", r"\bmethodology\b", r"منهجية"]),
        ("1.6 Feasibility Study", [r"feasibility\s+study", r"دراسة الجدوى"]),
        ("1.7 Report Organization", [r"report\s+organization", r"هيكلية التقرير"]),
        (
            "Chapter 2: Background & Literature Review",
            [r"chapter\s*2", r"literature\s+review", r"الدراسات السابقة"],
        ),
        (
            "Chapter 3: Requirements Analysis & Modeling",
            [r"chapter\s*3", r"requirements\s+analysis", r"تحليل المتطلبات"],
        ),
        ("3.2 Fact Finding Tools", [r"fact\s+finding", r"أدوات جمع البيانات"]),
        ("3.3 Functional & Non-Functional Requirements", [r"functional\s+requirements", r"المتطلبات الوظيفية"]),
        ("3.4 Scenarios", [r"\bscenarios\b", r"السيناريوهات"]),
        (
            "3.5 UML & E-R Diagrams",
            [
                r"use\s+case",
                r"class\s+diagram",
                r"e-?r\s+diagram",
                r"مخطط\s+حالة\s+الاستخدام",
                r"مخطط\s+الفئات",
                r"مخطط\s+الكيان",
            ],
        ),
    ]

    OPTIONAL_FINAL_CHAPTERS = [
        (
            "Chapter 4: Implementation & Testing",
            [
                r"chapter\s*4",
                r"implementation\s*(?:&|and)?\s*testing",
                r"system\s+implementation",
                r"الفصل\s+الرابع",
                r"التنفيذ\s+والاختبار",
            ],
        ),
        (
            "Chapter 5: Conclusion & Future Work",
            [
                r"chapter\s*5",
                r"conclusion\s*(?:&|and)?\s*future\s+work",
                r"future\s+work",
                r"الفصل\s+الخامس",
                r"الخاتمة",
                r"العمل\s+المستقبلي",
            ],
        ),
    ]

    @classmethod
    def evaluate_document_version(cls, doc_version: DocumentVersion) -> DocumentQualityReport:
        file_path = doc_version.file.path if doc_version.file else ""
        ext = os.path.splitext(file_path)[1].lower()

        if ext != ".docx" or not os.path.exists(file_path):
            report, _ = DocumentQualityReport.objects.update_or_create(
                document_version=doc_version,
                defaults={
                    "quality_score": 0.0,
                    "is_compliant": False,
                    "section_checks": [],
                    "formatting_checks": [],
                    "feedback_summary": [
                        "Uploaded file is not a Microsoft Word (.docx) document. "
                        "Please upload a .docx file to perform automated template verification."
                    ],
                },
            )
            return report

        doc = docx.Document(file_path)
        paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        full_text = "\n".join(paragraphs)
        word_count = len(full_text.split())

        # 1. Check Front Matter & Required Chapter Sections (54% required + 6% optional Ch 4–5 = 60%)
        section_results = []
        feedback_items = []
        all_required = cls.REQUIRED_FRONT_MATTER + cls.REQUIRED_CHAPTER_SECTIONS
        matched_sections = 0

        for label, patterns in all_required:
            found = any(re.search(pat, full_text, re.IGNORECASE) for pat in patterns)
            if found:
                matched_sections += 1
            else:
                feedback_items.append(
                    f"Missing required section: '{label}'. Ensure it matches the approved college template."
                )
            section_results.append({"section": label, "present": found})

        optional_points = 0.0
        per_optional_weight = 6.0 / len(cls.OPTIONAL_FINAL_CHAPTERS)
        for label, patterns in cls.OPTIONAL_FINAL_CHAPTERS:
            found = any(re.search(pat, full_text, re.IGNORECASE) for pat in patterns)
            if found:
                optional_points += per_optional_weight
            else:
                feedback_items.append(
                    f"Optional final-report section not found: '{label}' (include for final thesis submission)."
                )
            section_results.append({"section": label, "present": found, "optional": True})

        section_score = (matched_sections / len(all_required)) * 54.0 + optional_points

        # 2. Check Formatting, Headings, Tables, Figures & Duplicate Headings (40% of total score)
        formatting_results = []
        format_points = 0.0

        # Check A: Standard Heading Styles used (10 pts)
        heading_paras = [
            p.text.strip()
            for p in doc.paragraphs
            if p.style and p.style.name.startswith("Heading") and p.text.strip()
        ]
        has_structured_headings = len(heading_paras) >= 5
        if has_structured_headings:
            format_points += 10.0
        else:
            feedback_items.append(
                "Use official Word Heading styles ('Heading 1', 'Heading 2', 'Heading 3') "
                "so the Table of Contents can be generated automatically."
            )
        formatting_results.append(
            {
                "criterion": "Structured Word Heading Styles (Heading 1–3)",
                "passed": has_structured_headings,
                "detail": f"{len(heading_paras)} styled headings detected",
            }
        )

        # Check B: Duplicate consecutive chapter headings check (5 pts)
        duplicate_headings = []
        for i in range(1, len(paragraphs)):
            norm_curr = re.sub(r"\s+", "", paragraphs[i].lower())
            norm_prev = re.sub(r"\s+", "", paragraphs[i - 1].lower())
            if norm_curr == norm_prev and len(norm_curr) > 8:
                duplicate_headings.append(paragraphs[i][:50])
        no_duplicates = len(duplicate_headings) == 0
        if no_duplicates:
            format_points += 5.0
        else:
            feedback_items.append(
                f"Detected {len(duplicate_headings)} duplicated consecutive lines/headings "
                f"(e.g., '{duplicate_headings[0]}'). Remove redundant lines."
            )
        formatting_results.append(
            {
                "criterion": "No Duplicated Chapter/Cover Lines",
                "passed": no_duplicates,
                "detail": "Clean" if no_duplicates else f"{len(duplicate_headings)} duplicates found",
            }
        )

        # Check C: Structured Tables Presence (Use Case tables, Feasibility tables) (10 pts)
        table_count = len(doc.tables)
        has_tables = table_count >= 3
        if has_tables:
            format_points += 10.0
        else:
            feedback_items.append(
                f"Only {table_count} table(s) found. Include structured tables for Financial/Scheduling "
                "Feasibility, Literature Review, and Use Case Descriptions."
            )
        formatting_results.append(
            {
                "criterion": "Structured Analytical & Use Case Tables",
                "passed": has_tables,
                "detail": f"{table_count} tables found",
            }
        )

        # Check D: Figure Captions ("Figure 1", "الشكل 1", etc.) (5 pts)
        figure_captions = re.findall(
            r"\bFigure\s+\d+|(?:ال)?شكل\s*(?:\(\s*\d+\s*\)|\d+)",
            full_text,
            re.IGNORECASE,
        )
        has_figures = len(figure_captions) >= 3
        if has_figures:
            format_points += 5.0
        else:
            feedback_items.append(
                "Add numbered figure captions (e.g., 'Figure 1: ...' or 'الشكل 1: ...') below all UML and ER diagrams."
            )
        formatting_results.append(
            {
                "criterion": "Numbered Figure Captions",
                "passed": has_figures,
                "detail": f"{len(figure_captions)} figure captions detected",
            }
        )

        # Check E: Document Completeness / Word Count & Unfilled Placeholders (10 pts)
        has_placeholders = bool(re.search(r"(\.{6,}|-{4,})", full_text))
        adequate_length = word_count >= 1200 and not has_placeholders
        if adequate_length:
            format_points += 10.0
        else:
            if has_placeholders:
                feedback_items.append(
                    "Unfilled placeholders ('......' or '----') detected in Supervisor Certification "
                    "or Scheduling Feasibility. Complete all blank fields."
                )
            if word_count < 1200:
                feedback_items.append(
                    f"Document word count ({word_count} words) is below the recommended minimum (1,200+ words)."
                )
        formatting_results.append(
            {
                "criterion": "Completeness & No Blank Placeholders",
                "passed": adequate_length,
                "detail": f"{word_count} words | Placeholders: {'Found' if has_placeholders else 'None'}",
            }
        )

        total_score = round(section_score + format_points, 1)
        if not feedback_items:
            feedback_items.append(
                "Excellent! Your document complies with all required sections and formatting standards."
            )

        report, _ = DocumentQualityReport.objects.update_or_create(
            document_version=doc_version,
            defaults={
                "quality_score": total_score,
                "is_compliant": total_score >= 75.0,
                "section_checks": section_results,
                "formatting_checks": formatting_results,
                "feedback_summary": feedback_items,
            },
        )
        return report
