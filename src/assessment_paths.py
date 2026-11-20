"""Path validation for the isolated assessment's writable volume."""
from pathlib import Path


SERVING_PATHS = (Path("/app/models"), Path("/run/model-state"))


def resolve_assessment_output(path, *, serving_paths=SERVING_PATHS):
    candidate = Path(path)
    if not candidate.is_absolute() or ".." in candidate.parts:
        raise ValueError("Assessment output must be an absolute traversal-free path")

    current = Path(candidate.anchor)
    for part in candidate.parts[1:]:
        current /= part
        if current.is_symlink():
            raise ValueError("Assessment output cannot contain symlink components")

    resolved = candidate.resolve(strict=True)
    for serving_path in serving_paths:
        protected = Path(serving_path).resolve(strict=False)
        if resolved == protected or resolved.is_relative_to(protected) or \
                protected.is_relative_to(resolved):
            raise ValueError("Assessment output overlaps serving storage")
    return resolved
