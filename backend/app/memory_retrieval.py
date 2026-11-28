"""Provider-independent query planning; no catalog of personal facts or model calls."""
import re
from .memory.policy import normalize


def query_plan(message):
    value = normalize(message)
    words = re.findall(r"\w+", value)
    # General linguistic variants, not special cases for remembered subjects.
    variants = []
    for word in words:
        if len(word) > 4 and word.endswith("ies"):
            variants.append(word[:-3] + "y")
        elif len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
            variants.append(word[:-1])
    categories = ()
    if re.search(r"\b(?:my|me|i|we|our)\b", value):
        groups = (
            (r"\b(?:prefer\w*|favou?rite\w*|taste\w*|choice\w*|aesthetic\w*|colou?r\w*|palette\w*|shade\w*)\b", ("preference", "interest")),
            (r"\b(?:project\w*|building|working|work on)\b", ("project",)),
            (r"\b(?:goal\w*|aim\w*|achiev\w*|plan\w*)\b", ("goal",)),
            (r"\b(?:interest\w*|hobb\w*|enjoy\w*)\b", ("interest", "preference")),
        )
        for pattern, values in groups:
            if re.search(pattern, value):
                categories = tuple(dict.fromkeys((*categories, *values)))
    return message + " " + " ".join(variants), categories
