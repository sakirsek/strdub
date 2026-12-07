"""A problem the user has to fix (a stopped translation server, a missing model).

The server sends the code with an English text; the extension shows its own translation of the code
and falls back to the text for codes it does not know.
"""

from dataclasses import dataclass


@dataclass
class Problem:
    code: str      # stable id, e.g. "translator_unreachable"
    text: str      # English, for logs and as the fallback message
    arg: str = ""  # the one value the message names: a URL, a model name, an error

    def __str__(self) -> str:
        return self.text

    def json(self) -> dict:
        return {"problem": self.text, "problem_code": self.code, "problem_arg": self.arg}
