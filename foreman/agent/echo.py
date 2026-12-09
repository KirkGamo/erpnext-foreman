"""The walking skeleton's stand-in for the model: it repeats the user's words back in pieces."""

import re
from typing import Final

WORDS_PER_CHUNK: Final = 2
# With a pause between pieces, this keeps one long message from holding a worker for minutes.
MAX_CHUNKS: Final = 40

# A word with the whitespace after it, or whitespace on its own at the start.
_TOKEN = re.compile(r"\S+\s*|\s+")


def chunk_text(text: str, words_per_chunk: int = WORDS_PER_CHUNK, max_chunks: int = MAX_CHUNKS) -> list[str]:
	"""Split text into pieces of a few words each, at most `max_chunks` of them (the last takes the
	remainder). Joining the pieces gives back the text exactly."""
	if words_per_chunk < 1 or max_chunks < 1:
		raise ValueError("words_per_chunk and max_chunks must be at least 1")
	tokens = _TOKEN.findall(text)
	chunks = ["".join(tokens[i : i + words_per_chunk]) for i in range(0, len(tokens), words_per_chunk)]
	if len(chunks) > max_chunks:
		chunks[max_chunks - 1 :] = ["".join(chunks[max_chunks - 1 :])]
	return chunks
