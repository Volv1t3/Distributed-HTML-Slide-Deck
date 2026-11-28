"""Repository-owned deterministic account catalog loader."""

from __future__ import annotations

import json
import os
from pathlib import Path

from auth_dto import AccountCatalogDTO


CATALOG_PATH = Path(__file__).with_name("fixtures") / "auth" / "catalog-v1.json"
# Operator override for a cluster whose disks already activated an earlier catalog
# revision (e.g. a Stage E cluster upgraded in place keeps its original accounts;
# Stage G appended Santiago, which changes the fingerprint).
CATALOG_PATH_ENV = "AUTH_CATALOG_PATH"


def load_account_catalog(path: Path | None = None) -> AccountCatalogDTO:
    """Load and validate the frozen catalog independently of the process CWD."""

    if path is None:
        override = os.environ.get(CATALOG_PATH_ENV)
        path = Path(override) if override else CATALOG_PATH
    raw = json.loads(path.read_text(encoding="utf-8"))
    catalog = AccountCatalogDTO.model_validate(raw)
    return catalog.model_copy(
        update={"users": sorted(catalog.users, key=lambda user: user.profile.email)}
    )
