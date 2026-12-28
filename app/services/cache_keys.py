"""Centralized Redis cache key and version-namespace builders."""

from urllib.parse import quote


def _encode_filter(value: str | int | bool | None) -> str:
    """Normalize an optional filter value into a URL-safe Redis key segment."""
    if value is None:
        return "*"
    if isinstance(value, bool):
        return "1" if value else "0"
    return quote(str(value), safe="")


class CacheKeyBuilder:
    """Builds consistent Redis keys for items, detail views, and versioned lists."""

    def __init__(self, prefix: str = "edtech") -> None:
        self.prefix = prefix.strip(":")

    def _key(self, *parts: str) -> str:
        if not self.prefix:
            return ":".join(parts)
        return ":".join((self.prefix, *parts))

    # --- Course keys ---
    def course_item(self, course_id: int) -> str:
        """Key for a single Course payload."""
        return self._key("course", str(course_id))

    def course_item_version(self, course_id: int) -> str:
        """Version token guarding `course_item` against stale concurrent fills."""
        return self._key("course", str(course_id), "ver")

    def course_detail(self, course_id: int) -> str:
        """Key for a Course payload including its active StudyMaterials."""
        return self._key("course", str(course_id), "detail")

    def courses_list_version(self) -> str:
        """Version token for all paginated/filtered Course list queries."""
        return self._key("courses", "list", "ver")

    def courses_list(
        self,
        version: str,
        *,
        offset: int,
        limit: int,
        exam_category: str | None = None,
        is_published: bool | None = None,
    ) -> str:
        """Versioned key for a specific Course list query permutation."""
        return self._key(
            "courses",
            "list",
            f"v{version}",
            f"o={offset}",
            f"l={limit}",
            f"cat={_encode_filter(exam_category)}",
            f"pub={_encode_filter(is_published)}",
        )

    # --- StudyMaterial keys ---
    def material_item(self, material_id: int) -> str:
        """Key for a single StudyMaterial payload."""
        return self._key("material", str(material_id))

    def material_item_version(self, material_id: int) -> str:
        """Version token guarding `material_item` against stale concurrent fills."""
        return self._key("material", str(material_id), "ver")

    def materials_list_version(self) -> str:
        """Version token for global paginated/filtered StudyMaterial lists."""
        return self._key("materials", "list", "ver")

    def materials_list(
        self,
        version: str,
        *,
        offset: int,
        limit: int,
        course_id: int | None = None,
        subject: str | None = None,
        material_type: str | None = None,
    ) -> str:
        """Versioned key for a global StudyMaterial list query permutation."""
        return self._key(
            "materials",
            "list",
            f"v{version}",
            f"o={offset}",
            f"l={limit}",
            f"cid={_encode_filter(course_id)}",
            f"sub={_encode_filter(subject)}",
            f"type={_encode_filter(material_type)}",
        )

    def course_materials_version(self, course_id: int) -> str:
        """Version token for materials belonging to a specific Course (and its detail view)."""
        return self._key("course", str(course_id), "materials", "ver")

    def course_materials_list(
        self,
        course_id: int,
        version: str,
        *,
        offset: int,
        limit: int,
    ) -> str:
        """Versioned key for paginated StudyMaterials belonging to a specific Course."""
        return self._key(
            "course",
            str(course_id),
            "materials",
            f"v{version}",
            f"o={offset}",
            f"l={limit}",
        )
