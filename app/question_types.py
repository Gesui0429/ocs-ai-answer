"""Canonical text question types and their OCS platform aliases."""

import re
import json

SUBJECTIVE_TYPES = {"short_answer", "essay", "definition", "calculation", "programming", "subjective"}
COMPOSITE_TYPES = {"line", "fill", "reader", "common_options"}
ALIASES = {
    "single": "single", "single_choice": "single", "单选": "single", "单选题": "single",
    "multiple": "multiple", "multi": "multiple", "multiple_choice": "multiple", "多选": "multiple", "多选题": "multiple",
    "judgement": "judgement", "judgment": "judgement", "true_false": "judgement", "判断": "judgement", "判断题": "judgement",
    "completion": "completion", "blank": "completion", "fill_in_blank": "completion", "填空": "completion", "填空题": "completion",
    "short_answer": "short_answer", "shortanswer": "short_answer", "简答": "short_answer", "简答题": "short_answer", "问答": "short_answer", "问答题": "short_answer",
    "essay": "essay", "论述": "essay", "论述题": "essay",
    "definition": "definition", "名词解释": "definition",
    "calculation": "calculation", "计算": "calculation", "计算题": "calculation", "分录题": "calculation",
    "programming": "programming", "程序题": "programming", "编程题": "programming",
    "subjective": "subjective", "主观题": "subjective",
    "line": "line", "matching": "line", "连线题": "line",
    "fill": "fill", "cloze": "fill", "完形填空": "fill",
    "reader": "reader", "reading": "reader", "阅读理解": "reader",
    "common_options": "common_options", "共用选项题": "common_options",
}
CX_TYPES = {
    "0": "single", "1": "multiple", "2": "short_answer", "3": "judgement",
    "4": "completion", "5": "definition", "6": "essay", "7": "calculation",
    "8": "subjective", "9": "calculation", "10": "subjective", "11": "line",
    "14": "fill", "15": "reader", "20": "common_options",
}


def normalize_question_type(qtype: str, title: str = "", question_type: str = "") -> str:
    label = question_type.strip().lower().replace("-", "_").replace(" ", "_")
    if label.startswith("cx:"):
        return CX_TYPES.get(label[3:], "unknown")
    if label in ALIASES:
        return ALIASES[label]
    for word in ["完形填空", "阅读理解", "共用选项题", "名词解释", "编程题", "程序题", "论述", "简答", "问答", "计算", "分录题", "多选", "单选", "判断", "填空", "连线题", "主观题"]:
        if word in question_type:
            return ALIASES[word]
    kind = ALIASES.get(qtype.strip().lower().replace("-", "_"), "unknown")
    if kind in {"completion", "unknown"}:
        match = re.match(r"^\s*(?:[（(【\[])?(简答题|问答题|论述题|名词解释|计算题|编程题|主观题|填空题|多选题|单选题|判断题)", title)
        if match:
            return ALIASES[match[1]]
    return kind


def is_text_answer(qtype: str, answer: str) -> bool:
    if qtype in SUBJECTIVE_TYPES:
        return True
    if qtype not in {"completion", "unknown"}:
        return False
    try:
        return not isinstance(json.loads(answer), list)
    except json.JSONDecodeError:
        return True
