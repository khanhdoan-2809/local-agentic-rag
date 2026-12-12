"""
Fast path for small talk: answer "hi", "what is your name", "cảm ơn" without the LLM.

Only an exact match of the WHOLE message counts. "chào bạn, lãi suất vay là bao nhiêu?"
is a real question and must go to the agent, so nothing here matches on a prefix.
"""

from __future__ import annotations

import re
import unicodedata

ASSISTANT_NAME_VI = "Trợ lý tài liệu"
ASSISTANT_NAME_EN = "Document Assistant"

REPLIES = {
    ("greeting", "vi"): (
        f"Xin chào! Tôi là {ASSISTANT_NAME_VI}. "
        "Bạn muốn hỏi gì về tài liệu của mình?"
    ),
    ("greeting", "en"): (
        f"Hello! I'm the {ASSISTANT_NAME_EN}. "
        "What would you like to know about your documents?"
    ),
    ("identity", "vi"): (
        f"Tôi là {ASSISTANT_NAME_VI}. Tôi trả lời câu hỏi dựa trên các tài liệu "
        "bạn đã nạp vào hệ thống và trích dẫn nguồn cho từng ý."
    ),
    ("identity", "en"): (
        f"I'm the {ASSISTANT_NAME_EN}. I answer questions from the documents "
        "you have indexed and cite the source for each fact."
    ),
    ("thanks", "vi"): "Không có gì! Bạn cần hỏi thêm gì cứ hỏi nhé.",
    ("thanks", "en"): "You're welcome! Ask me anything else about your documents.",
}

# Written as normalize() leaves them: lower case, no accents, no punctuation.
# So "Xin chào!", "xin chao" and "XIN CHÀO" all match "xin chao".
PHRASES = {
    ("greeting", "vi"): [
        "xin chao", "chao", "chao ban", "xin chao ban", "chao em", "alo",
    ],
    ("greeting", "en"): [
        "hi", "hello", "hey", "hi there", "hello there",
        "good morning", "good afternoon", "good evening",
    ],
    ("identity", "vi"): [
        "ban la ai", "ten ban la gi", "ban ten gi", "ban ten la gi",
        "em la ai", "em ten gi", "ban la gi",
    ],
    ("identity", "en"): [
        "who are you", "what is your name", "whats your name",
        "what are you", "your name",
    ],
    ("thanks", "vi"): [
        "cam on", "cam on ban", "cam on nhieu", "cam on em",
        "xin cam on", "cam on nhe",
    ],
    ("thanks", "en"): [
        "thanks", "thank you", "thank you very much", "thanks a lot", "thx",
    ],
}

# Built once: phrase -> reply. Like a routing table, looked up in O(1).
_ROUTES = {
    phrase: REPLIES[kind]
    for kind, phrases in PHRASES.items()
    for phrase in phrases
}


def normalize(text: str) -> str:
    """
    Lower case, Vietnamese accents removed, punctuation and emoji removed,
    spaces collapsed: "  Xin CHÀO!! 👋 " -> "xin chao".
    """

    # NFD splits "à" into "a" + a combining accent; dropping the accents works for
    # both composed and decomposed input (keyboards and browsers send either).
    decomposed = unicodedata.normalize("NFD", text.casefold())
    without_accents = "".join(
        char for char in decomposed if not unicodedata.combining(char)
    ).replace("đ", "d")
    without_punctuation = re.sub(r"[^\w\s]", "", without_accents)

    return " ".join(without_punctuation.split())


def small_talk_reply(message: str) -> str | None:
    """The canned reply when the whole message is small talk, else None."""

    return _ROUTES.get(normalize(message))
