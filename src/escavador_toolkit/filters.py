"""Local process filtering primitives."""
from dataclasses import dataclass
import re
import unicodedata


def normalize(value: str) -> str:
    """Normalize case and accents."""
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold())
                   if not unicodedata.combining(c))


@dataclass(frozen=True)
class ProcessFilters:
    """Match explicit field groups; exclusions always take precedence."""
    involved_include: tuple[str, ...] = ()
    involved_exclude: tuple[str, ...] = ()
    type_include: tuple[str, ...] = ()
    type_exclude: tuple[str, ...] = ()
    description_include: tuple[str, ...] = ()
    description_exclude: tuple[str, ...] = ()
    operator: str = "and"
    match_mode: str = "contains"

    def __post_init__(self):
        if self.operator not in {"and", "or"}:
            raise ValueError("Invalid operator")
        if self.match_mode not in {"contains", "regex"}:
            raise ValueError("Invalid match mode")
        if self.match_mode == "regex":
            for name in ("involved", "type", "description"):
                for suffix in ("include", "exclude"):
                    for pattern in getattr(self, f"{name}_{suffix}"):
                        re.compile(pattern, re.IGNORECASE)

    def matches(self, *, involved: str, type: str, description: str) -> bool:
        """Evaluate extracted text; terms within a group use OR."""
        def match(term, value):
            if self.match_mode == "regex":
                return re.search(term, value, re.IGNORECASE) is not None
            return normalize(term) in normalize(value)

        groups = []
        for name, value in (("involved", involved), ("type", type),
                            ("description", description)):
            if any(match(t, value) for t in getattr(self, f"{name}_exclude")):
                return False
            terms = getattr(self, f"{name}_include")
            if terms:
                groups.append(any(match(t, value) for t in terms))
        return not groups or (all(groups) if self.operator == "and" else any(groups))
