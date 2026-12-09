"""The walking skeleton's stand-in for the model: it repeats the user's words back in pieces."""

import re
from typing import Final

WORDS_PER_CHUNK: Final = 2

# A word with the whitespace after it, or whitespace on its own at the start.
_TOKEN = re.compile(r"\S+\s*|\s+")


def chunk_text(text: str, words_per_chunk: int = WORDS_PER_CHUNK) -> list[str]:
	"""Split text into pieces of a few words each. Joining the pieces gives back the text exactly."""
	if words_per_chunk < 1:
		raise ValueError("words_per_chunk must be at least 1")
	tokens = _TOKEN.findall(text)
	return ["".join(tokens[i : i + words_per_chunk]) for i in range(0, len(tokens), words_per_chunk)]
