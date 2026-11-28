"""Versioned committed command models and canonical client-request identity."""

from __future__ import annotations

from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import Field, StrictBool, StrictInt, StrictStr, field_validator, model_validator

from dto_base import StrictDTO, canonical_bytes, sha256_json
from auth_dto import (
    InitializeAuthCatalogPayloadDTO,
    IssueAccessTokenPayloadDTO,
    ActorStampDTO,
    RevokeAccessTokenPayloadDTO,
    UpgradeAuthSchemaV2PayloadDTO,
    auth_catalog_activation_request_id,
    auth_schema_upgrade_request_id,
    issue_access_token_command_fingerprint,
)
from tlv_registry import TLVBlockDTO, TLVRegistry

PRESENTATION_SCHEMA_RESERVED_CLIENT_ID = "_presentation_schema"


def _check_unique_snapshot_ids(slides: list) -> None:
    slide_ids = [slide.metadata.slide_id for slide in slides]
    if len(slide_ids) != len(set(slide_ids)):
        raise ValueError("duplicate slide ID")
    element_ids = [element.element_id for slide in slides for element in slide.elements]
    if len(element_ids) != len(set(element_ids)):
        raise ValueError("duplicate element ID")


class KVPutPayloadDTO(StrictDTO):
    key: StrictStr = Field(min_length=1, max_length=256)
    value: StrictStr = Field(max_length=10_000)


class PresentationMetadataDTO(StrictDTO):
    """Validated non-authoritative metadata captured by a first publication."""

    deck_id: UUID
    name: StrictStr = Field(min_length=1)
    owner_session_id: UUID
    width_px: StrictInt = Field(ge=320, le=3840)
    height_px: StrictInt = Field(ge=320, le=3840)


class SlideMetadataDTO(StrictDTO):
    slide_id: UUID
    background: StrictStr = Field(pattern=r"^#[0-9A-F]{8}$")


class TextElementConfigurationDTO(StrictDTO):
    content: StrictStr = Field(max_length=10_000)
    font_families: list[StrictStr] = Field(default_factory=list, max_length=16)
    generic_fallback: Literal["sans-serif", "serif", "monospace"]
    font_size: StrictInt = Field(ge=0)
    color: StrictStr = Field(pattern=r"^#[0-9A-F]{8}$")
    x: StrictInt
    y: StrictInt
    z_index: StrictInt = 0
    bold: StrictBool = False
    italic: StrictBool = False
    underline: StrictBool = False
    strikethrough: StrictBool = False
    align: Literal["left", "center", "right", "justify"] = "left"
    line_spacing: StrictInt = Field(default=0, ge=0)
    indentation: StrictInt = Field(default=0, ge=0)

    @field_validator("font_families")
    @classmethod
    def require_bounded_font_family_names(cls, value: list[str]) -> list[str]:
        if any(not family or len(family) > 120 for family in value):
            raise ValueError("font family names must be non-empty and at most 120 characters")
        return value


class ShapeElementConfigurationDTO(StrictDTO):
    x: StrictInt
    y: StrictInt
    width: StrictInt = Field(gt=0)
    height: StrictInt = Field(gt=0)
    scale_basis_points: StrictInt = Field(ge=0)
    rotation_centidegrees: StrictInt = Field(ge=0, lt=36000)
    fill: StrictStr = Field(pattern=r"^#[0-9A-F]{8}$")
    border_color: StrictStr = Field(pattern=r"^#[0-9A-F]{8}$")
    border_style: Literal["solid", "dashed", "dotted"]
    border_thickness: StrictInt = Field(ge=0)
    z_index: StrictInt = 0
    sides: StrictInt | None = Field(default=None, ge=3, le=64)
    vertices: list[tuple[StrictInt, StrictInt]] | None = Field(default=None, max_length=128)


class PresentationElementDTO(StrictDTO):
    element_id: UUID
    kind: Literal[
        "heading",
        "subtitle",
        "text_box",
        "rectangle",
        "square",
        "circle",
        "triangle",
        "regular_polygon",
        "irregular_polygon",
    ]
    version: Literal[1] = 1
    configuration: TextElementConfigurationDTO | ShapeElementConfigurationDTO

    @model_validator(mode="after")
    def require_configuration_for_kind(self) -> "PresentationElementDTO":
        text_kinds = {"heading", "subtitle", "text_box"}
        if (self.kind in text_kinds) != isinstance(self.configuration, TextElementConfigurationDTO):
            raise ValueError("element kind does not match its typed configuration")
        if self.kind in text_kinds:
            return self
        if self.kind in {"square", "circle"} and self.configuration.width != self.configuration.height:
            raise ValueError("squares and circles require equal width and height")
        if self.kind in {"rectangle", "square", "circle"} and (
            self.configuration.sides is not None or self.configuration.vertices is not None
        ):
            raise ValueError("basic shapes cannot carry polygon data")
        if self.kind == "triangle" and self.configuration.sides != 3:
            raise ValueError("triangles require three sides")
        if self.kind == "triangle" and self.configuration.vertices is not None:
            raise ValueError("triangles cannot carry irregular vertices")
        if self.kind == "regular_polygon" and (
            self.configuration.sides is None or self.configuration.vertices is not None
        ):
            raise ValueError("regular polygons require sides and cannot carry vertices")
        if self.kind == "irregular_polygon" and (
            self.configuration.sides is not None
            or self.configuration.vertices is None
            or len(self.configuration.vertices) < 3
        ):
            raise ValueError("irregular polygons require at least three vertices")
        return self


class PublishedSlideDTO(StrictDTO):
    metadata: SlideMetadataDTO
    elements: list[PresentationElementDTO] = Field(default_factory=list, max_length=512)

    @model_validator(mode="after")
    def require_unique_element_ids(self) -> "PublishedSlideDTO":
        element_ids = [element.element_id for element in self.elements]
        if len(element_ids) != len(set(element_ids)):
            raise ValueError("duplicate element ID")
        return self


class PresentationSnapshotV2DTO(StrictDTO):
    schema_version: Literal[2]
    metadata: PresentationMetadataDTO
    slides: list[PublishedSlideDTO] = Field(default_factory=list, max_length=256)

    @model_validator(mode="before")
    @classmethod
    def require_integer_schema_version(cls, value: object) -> object:
        if isinstance(value, dict) and type(value.get("schema_version")) is not int:
            raise ValueError("presentation schema must be integer 2")
        return value

    @model_validator(mode="after")
    def require_unique_snapshot_ids(self) -> "PresentationSnapshotV2DTO":
        _check_unique_snapshot_ids(self.slides)
        return self


class PresentationMetadataV3DTO(PresentationMetadataDTO):
    owner_user_id: UUID


class PresentationSnapshotV3DTO(StrictDTO):
    schema_version: Literal[3]
    metadata: PresentationMetadataV3DTO
    slides: list[PublishedSlideDTO] = Field(default_factory=list, max_length=256)

    @model_validator(mode="before")
    @classmethod
    def require_integer_schema_version(cls, value: object) -> object:
        if isinstance(value, dict) and type(value.get("schema_version")) is not int:
            raise ValueError("presentation schema must be integer 3")
        return value

    @model_validator(mode="after")
    def require_unique_snapshot_ids(self) -> "PresentationSnapshotV3DTO":
        _check_unique_snapshot_ids(self.slides)
        return self


# Existing local clients use the historical name for their v2 draft contract.
PresentationSnapshotDTO = PresentationSnapshotV2DTO


class PublishDeckPayloadDTO(ActorStampDTO):
    presentation: Annotated[PresentationSnapshotV2DTO | PresentationSnapshotV3DTO, Field(discriminator="schema_version")]

    @model_validator(mode="before")
    @classmethod
    def require_integer_presentation_version(cls, value: object) -> object:
        if isinstance(value, dict):
            presentation = value.get("presentation")
            if isinstance(presentation, dict) and type(presentation.get("schema_version")) is not int:
                raise ValueError("presentation schema version must be an integer")
        return value


class StructuralCommandPayloadDTO(ActorStampDTO):
    """Shared optimistic-concurrency precondition for slide structure changes."""

    expected_deck_version: StrictInt = Field(ge=0)


class CreateSlidePayloadDTO(StructuralCommandPayloadDTO):
    """Create one empty slide at a deterministic position in an active deck."""

    slide: PublishedSlideDTO
    insert_after_slide_id: UUID | None = None

    @model_validator(mode="after")
    def require_empty_initial_slide(self) -> "CreateSlidePayloadDTO":
        if self.slide.elements:
            raise ValueError("create_slide cannot create descendant elements")
        return self


class DeleteSlidePayloadDTO(StructuralCommandPayloadDTO):
    slide_id: UUID


class ReorderSlidesPayloadDTO(StructuralCommandPayloadDTO):
    slide_ids: list[UUID] = Field(max_length=256)


class CreateElementPayloadDTO(ActorStampDTO):
    """Create one typed element and grant its first fencing lock atomically."""

    slide_id: UUID
    element: PresentationElementDTO


class ElementLockPayloadDTO(ActorStampDTO):
    """Identify an element and prove ownership of its current lock generation."""

    element_id: UUID
    fencing_token: StrictInt = Field(ge=1)


class RenewLockPayloadDTO(ActorStampDTO):
    """Prove ownership and request a lease epoch increment for one element lock."""

    element_id: UUID
    fencing_token: StrictInt = Field(ge=1)


class ExpireLockPayloadDTO(StrictDTO):
    """Internal leader command: expire a lock only when token and epoch match exactly."""

    element_id: UUID
    expected_token: StrictInt = Field(ge=1)
    expected_lease_epoch: StrictInt = Field(ge=0)


class AcquireLockPayloadDTO(ActorStampDTO):
    element_id: UUID


class SlideSettingsPatchDTO(StrictDTO):
    """Typed nonempty patch for slide-scoped settings; only background is patchable."""

    background: StrictStr = Field(pattern=r"^#[0-9A-F]{8}$")



class UpdateSlideSettingsPayloadDTO(ActorStampDTO):
    """Atomic partial replacement of slide settings using optimistic concurrency."""

    slide_id: UUID
    expected_slide_settings_version: StrictInt = Field(ge=0)
    patch: SlideSettingsPatchDTO


class GrantAccessPayloadDTO(ActorStampDTO):
    """Owner-issued upsert of a VIEW or EDIT grant to a registered User Account that is not the deck owner."""

    target_user_id: UUID
    access_level: Literal["VIEW", "EDIT"]
    expected_access_version: StrictInt = Field(ge=0)


class RevokeAccessPayloadDTO(ActorStampDTO):
    """Owner-issued removal of an existing grant from a registered User Account that is not the deck owner."""

    target_user_id: UUID
    expected_access_version: StrictInt = Field(ge=0)


class UpdateElementPayloadDTO(ElementLockPayloadDTO):
    """One atomic partial replacement of a typed element configuration."""

    expected_version: StrictInt = Field(ge=1)
    patch: dict[str, Any] = Field(min_length=1)

    @field_validator("patch")
    @classmethod
    def require_canonical_patch(cls, value: dict[str, Any]) -> dict[str, Any]:
        canonical_bytes(value)
        return value


class DeleteElementPayloadDTO(ElementLockPayloadDTO):
    expected_version: StrictInt = Field(ge=1)


class DeckSettingsPatchDTO(StrictDTO):
    """Nonempty partial patch for Deck Settings (name, width_px, height_px)."""

    name: StrictStr | None = Field(default=None, min_length=1)
    width_px: StrictInt | None = Field(default=None, ge=320, le=3840)
    height_px: StrictInt | None = Field(default=None, ge=320, le=3840)

    @model_validator(mode="after")
    def require_at_least_one_field(self) -> "DeckSettingsPatchDTO":
        if self.name is None and self.width_px is None and self.height_px is None:
            raise ValueError("deck settings patch must contain at least one field")
        return self


class UpdateDeckSettingsPayloadDTO(ActorStampDTO):
    """Payload for the update_deck_settings committed command.

    actor fields are server-stamped at admission; callers must never supply
    them directly.  All three are present together or all absent (backward-
    compatible actorless legacy commands below enforced_from_index).
    """

    expected_deck_settings_version: StrictInt = Field(ge=0)
    patch: DeckSettingsPatchDTO


class ClientResultDTO(StrictDTO):
    status: StrictStr = Field(min_length=1, max_length=80)
    value: Any | None = None
    version: StrictInt | None = Field(default=None, ge=0)
    details: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def require_json_result(self) -> "ClientResultDTO":
        canonical_bytes({"value": self.value, "details": self.details})
        return self


class CommandEnvelopeDTO(StrictDTO):
    command_schema_version: Literal[1]
    request_id: StrictStr = Field(min_length=1, max_length=128)
    client_id: StrictStr = Field(min_length=1, max_length=128)
    session_id: UUID | None = None
    origin_node_uuid: UUID
    submitted_at_utc: datetime | None = None
    deck_id: UUID | None = None
    operation: StrictStr = Field(min_length=1, max_length=80)
    expected_version: StrictInt | None = Field(default=None, ge=0)
    payload: dict[str, Any]
    blocks: list[TLVBlockDTO] = Field(default_factory=list, max_length=64)

    @field_validator("command_schema_version", mode="before")
    @classmethod
    def require_integer_schema_version(cls, value: object) -> object:
        if type(value) is not int or value != 1:
            raise ValueError("command schema must be integer 1")
        return value

    @field_validator("submitted_at_utc")
    @classmethod
    def require_utc_audit_time(cls, value: datetime | None) -> datetime | None:
        if value is not None and (
            value.tzinfo is None or value.utcoffset() != timedelta(0)
        ):
            raise ValueError("submitted_at_utc must be UTC")
        return value

    @field_validator("payload")
    @classmethod
    def require_json_payload(cls, value: dict[str, Any]) -> dict[str, Any]:
        canonical_bytes(value)
        return value

    @model_validator(mode="after")
    def validate_extensions_and_read_marker(self) -> "CommandEnvelopeDTO":
        TLVRegistry().validate_blocks(self.blocks)
        if self.operation != "kv_get" and "local" in self.payload:
            raise ValueError("local is only valid for local read metadata")
        return self


BEARER_GUARDED_OPERATIONS: frozenset[str] = frozenset({
    "revoke_access_token",
    "publish_deck",
    "grant_access",
    "revoke_access",
    "create_slide",
    "delete_slide",
    "reorder_slides",
    "create_element",
    "update_element",
    "delete_element",
    "acquire_lock",
    "release_lock",
    "renew_lock",
    "update_deck_settings",
    "update_slide_settings",
})

BEARER_OPTIONAL_OPERATIONS: frozenset[str] = BEARER_GUARDED_OPERATIONS - {"update_deck_settings"}

class DeckRole(StrEnum):
    """Effective Access of one account on one deck (ADR-014/015).

    ``OWNER`` and ``NONE`` are classifications; only ``VIEW`` and ``EDIT`` are
    grantable levels. Members are ``str`` and equal their wire value.
    """

    OWNER = "OWNER"
    EDIT = "EDIT"
    VIEW = "VIEW"
    NONE = "NONE"


GRANTABLE_ROLES: frozenset[DeckRole] = frozenset({DeckRole.VIEW, DeckRole.EDIT})
# Roles that may run a role-guarded deck mutation (ADR-014); grant changes need OWNER.
EDITING_ROLES: frozenset[DeckRole] = frozenset({DeckRole.OWNER, DeckRole.EDIT})


class AccessChangeStatus(StrEnum):
    """Result statuses of owner-only ``grant_access``/``revoke_access`` (ADR-013)."""

    ACCESS_GRANTED = "ACCESS_GRANTED"
    ACCESS_UPDATED = "ACCESS_UPDATED"
    ACCESS_UNCHANGED = "ACCESS_UNCHANGED"
    ACCESS_REVOKED = "ACCESS_REVOKED"
    ACCESS_NOT_FOUND = "ACCESS_NOT_FOUND"
    ACCESS_VERSION_CONFLICT = "ACCESS_VERSION_CONFLICT"
    INVALID_ACCESS_TARGET = "INVALID_ACCESS_TARGET"
    INVALID_TARGET_USER = "INVALID_TARGET_USER"


# ``refresh_element`` is an exact alias of ``authoritative_refresh_element``.
AUTHORITATIVE_REFRESH_OPERATIONS: frozenset[str] = frozenset({
    "authoritative_refresh_element", "refresh_element",
})
# Reads answered with the same element observation projection as ``get_element``.
ELEMENT_OBSERVATION_READ_OPERATIONS: frozenset[str] = (
    frozenset({"get_element"}) | AUTHORITATIVE_REFRESH_OPERATIONS
)

# Stage F (ADR-015/017): shared-deck content reads that require a current
# VIEW-or-higher role. ``refresh_element`` is an exact alias of
# ``authoritative_refresh_element``; both honour the caller's min_commit_index.
PROTECTED_CONTENT_READ_OPERATIONS: frozenset[str] = frozenset({
    "get_deck_preview",
    "get_slide",
    "get_element",
    "read_lock_status",
    "authoritative_refresh_element",
    "refresh_element",
})

# Stage F (ADR-018 §3/§5): OWNER-only access-management reads. Non-owners and
# unknown decks receive the same bare ACCESS_DENIED as protected content reads.
OWNER_MANAGEMENT_READ_OPERATIONS: frozenset[str] = frozenset({
    "query_access_state",
    "resolve_registered_user",
})

# Stage G (ADR-021): self-only cross-deck discovery of the caller's
# non-NONE decks. Like ``query_grants`` it is allowed with no current role.
MAX_ACCESSIBLE_DECKS = 256

# Every read served only by the current leader after a fresh, bearer-checked
# ReadIndex barrier. ``query_grants`` and ``list_accessible_decks`` are
# self-permission discovery and are allowed for an authenticated caller with
# no current role.
PROTECTED_READ_OPERATIONS: frozenset[str] = (
    PROTECTED_CONTENT_READ_OPERATIONS | OWNER_MANAGEMENT_READ_OPERATIONS | {
        "query_grants", "query_operation_receipt", "list_accessible_decks",
    }
)


def command_fingerprint(command: CommandEnvelopeDTO | dict[str, Any]) -> str:
    """Hash the logical client request, excluding origin and audit metadata.

    For bearer-guarded operations the ``credential_id`` and
    ``credential_generation`` fields are excluded so that a bearer rotation
    (which replaces both) does not invalidate an already-stored dedup result
    for the same business intention. ``authenticated_actor_user_id`` IS
    included so that a different actor on the same client_id/request_id
    produces ``REQUEST_ID_REUSE``.
    """

    envelope = (
        command
        if isinstance(command, CommandEnvelopeDTO)
        else CommandEnvelopeDTO.model_validate(command)
    )
    if envelope.operation == "issue_access_token":
        return issue_access_token_command_fingerprint(
            client_id=envelope.client_id,
            payload=envelope.payload,
        )
    fingerprint_payload = envelope.payload
    if envelope.operation in BEARER_GUARDED_OPERATIONS:
        # The credential reference and its generation are transient proof material,
        # not part of the logical request. Excluding both lets a pending intention
        # retry with its original request ID after reauthentication rotates the
        # credential (spec §5, §8.2, §9). ``authenticated_actor_user_id`` stays in
        # so a different actor under the same (client_id, request_id) is reuse.
        fingerprint_payload = {
            k: v for k, v in fingerprint_payload.items()
            if k not in {"credential_generation", "credential_id"}
        }
    return sha256_json(
        {
            "client_id": envelope.client_id,
            "session_id": str(envelope.session_id) if envelope.session_id is not None else None,
            "deck_id": str(envelope.deck_id) if envelope.deck_id is not None else None,
            "operation": envelope.operation,
            "payload": fingerprint_payload,
            "blocks": [block.model_dump(mode="json") for block in envelope.blocks],
        }
    )


def _matches_deterministic_request_id(request_id: str, expected: str) -> bool:
    """Accept the canonical ID or a positive decimal collision suffix."""
    if request_id == expected:
        return True
    prefix = f"{expected}:"
    if not request_id.startswith(prefix):
        return False
    suffix = request_id[len(prefix):]
    return suffix.isascii() and suffix.isdecimal() and not suffix.startswith("0")


def presentation_schema_activation_request_id(ordinal: int = 0) -> str:
    if ordinal < 0:
        raise ValueError("activation ordinal must be nonnegative")
    base = "activate-presentation-schema-v3"
    return base if ordinal == 0 else f"{base}:{ordinal}"


LEGACY_DECK_MIGRATION_RESERVED_CLIENT_ID = "_legacy_deck_migration"


class MigrateLegacyDeckPayloadDTO(StrictDTO):
    """Internal v2 -> v3 migration claim (ADR-018 §4).

    The payload only *names* the original publication request; it is never
    proof. The applying replica derives the verification context from its own
    retained committed log entry and request-result record for that request.
    """

    original_client_id: StrictStr = Field(min_length=1, max_length=128)
    original_request_id: StrictStr = Field(min_length=1, max_length=128)
    owner_user_id: UUID


def legacy_deck_migration_request_id(deck_id: UUID | str, ordinal: int = 0) -> str:
    if ordinal < 0:
        raise ValueError("migration ordinal must be nonnegative")
    base = f"migrate-legacy-deck:{UUID(str(deck_id))}"
    return base if ordinal == 0 else f"{base}:{ordinal}"


def legacy_deck_migration_command(
    *,
    deck_id: UUID | str,
    original_client_id: str,
    original_request_id: str,
    owner_user_id: UUID | str,
    origin_node_uuid: UUID,
    ordinal: int = 0,
) -> CommandEnvelopeDTO:
    """Build the internal, deterministic-identity legacy deck migration command."""
    return CommandEnvelopeDTO(
        command_schema_version=1,
        request_id=legacy_deck_migration_request_id(deck_id, ordinal),
        client_id=LEGACY_DECK_MIGRATION_RESERVED_CLIENT_ID,
        origin_node_uuid=origin_node_uuid,
        deck_id=UUID(str(deck_id)),
        operation="migrate_legacy_deck",
        payload=MigrateLegacyDeckPayloadDTO(
            original_client_id=original_client_id,
            original_request_id=original_request_id,
            owner_user_id=UUID(str(owner_user_id)),
        ).model_dump(mode="json"),
    )


def _validate_access_command(command: CommandEnvelopeDTO) -> None:
    payload_cls = GrantAccessPayloadDTO if command.operation == "grant_access" else RevokeAccessPayloadDTO
    if command.deck_id is None:
        raise ValueError(f"{command.operation} requires envelope deck_id")
    if command.session_id is not None:
        raise ValueError(f"{command.operation} cannot target an editor session")
    payload_cls.model_validate(command.payload)
    if command.blocks:
        raise ValueError(f"{command.operation} does not accept command extension blocks")


def validate_committed_command(command: CommandEnvelopeDTO) -> None:
    """Validate commands before Raft admission and deterministic application."""

    if len(canonical_bytes(command.model_dump(mode="json"))) > 1_000_000:
        raise ValueError("canonical command exceeds the protocol size limit")
    if command.operation == "kv_put":
        KVPutPayloadDTO.model_validate(command.payload)
        return
    if command.operation == "raft.noop":
        if command.payload or command.blocks:
            raise ValueError("raft.noop cannot carry payload or TLV blocks")
        return
    if command.operation == "initialize_auth_catalog":
        if command.client_id != "_auth_catalog":
            raise ValueError("initialize_auth_catalog requires the reserved internal client")
        if command.deck_id is not None or command.session_id is not None:
            raise ValueError("initialize_auth_catalog cannot target a deck or editor session")
        if command.blocks:
            raise ValueError("initialize_auth_catalog does not accept command extension blocks")
        payload = InitializeAuthCatalogPayloadDTO.model_validate(command.payload)
        expected_request_id = auth_catalog_activation_request_id(payload.catalog_fingerprint)
        if not _matches_deterministic_request_id(command.request_id, expected_request_id):
            raise ValueError("initialize_auth_catalog requires its deterministic request ID")
        return
    if command.operation == "upgrade_auth_schema_v2":
        if command.client_id != "_auth_schema":
            raise ValueError("schema upgrade requires the reserved internal client")
        if command.deck_id is not None or command.session_id is not None or command.blocks:
            raise ValueError("schema upgrade cannot target deck, editor session, or extensions")
        payload = UpgradeAuthSchemaV2PayloadDTO.model_validate(command.payload)
        expected = auth_schema_upgrade_request_id(payload.catalog_fingerprint)
        if not _matches_deterministic_request_id(command.request_id, expected):
            raise ValueError("schema upgrade requires its deterministic request ID")
        return
    if command.operation == "activate_presentation_schema_v3":
        if command.client_id != PRESENTATION_SCHEMA_RESERVED_CLIENT_ID:
            raise ValueError("presentation activation requires the reserved internal client")
        if command.deck_id is not None or command.session_id is not None or command.blocks or command.payload:
            raise ValueError("presentation activation cannot target a resource or carry payload")
        if not _matches_deterministic_request_id(command.request_id, presentation_schema_activation_request_id()):
            raise ValueError("presentation activation requires its deterministic request ID")
        return
    if command.operation == "migrate_legacy_deck":
        if command.client_id != LEGACY_DECK_MIGRATION_RESERVED_CLIENT_ID:
            raise ValueError("legacy deck migration requires the reserved internal client")
        if command.deck_id is None or command.session_id is not None or command.blocks:
            raise ValueError("legacy deck migration targets exactly one deck and no session or extensions")
        MigrateLegacyDeckPayloadDTO.model_validate(command.payload)
        if not _matches_deterministic_request_id(
            command.request_id, legacy_deck_migration_request_id(command.deck_id),
        ):
            raise ValueError("legacy deck migration requires its deterministic request ID")
        return
    if command.operation == "issue_access_token":
        # Only a password-admitted leader may propose this command. The public
        # request adapter must never expose this operation directly.
        if command.deck_id is not None or command.session_id is not None:
            raise ValueError("credential issuance cannot target a deck or editor session")
        if command.blocks:
            raise ValueError("credential issuance cannot carry extension blocks")
        payload = IssueAccessTokenPayloadDTO.model_validate(command.payload)
        if command.client_id != str(payload.client_id):
            raise ValueError("issuance client_id must match its payload")
        return
    if command.operation == "revoke_access_token":
        if command.deck_id is not None or command.session_id is not None or command.blocks:
            raise ValueError("revocation cannot target a deck, editor session, or extensions")
        payload = RevokeAccessTokenPayloadDTO.model_validate(command.payload)
        if command.client_id != str(payload.client_id):
            raise ValueError("revocation client_id must match its payload")
        return
    if command.operation == "publish_deck":
        payload = PublishDeckPayloadDTO.model_validate(command.payload)
        if command.deck_id != payload.presentation.metadata.deck_id:
            raise ValueError("publish_deck envelope deck_id must match presentation metadata")
        if command.blocks:
            raise ValueError("publish_deck does not accept command extension blocks")
        return
    if command.operation == "create_slide":
        if command.deck_id is None:
            raise ValueError("create_slide requires envelope deck_id")
        CreateSlidePayloadDTO.model_validate(command.payload)
        if command.blocks:
            raise ValueError("create_slide does not accept command extension blocks")
        return
    if command.operation == "delete_slide":
        if command.deck_id is None:
            raise ValueError("delete_slide requires envelope deck_id")
        DeleteSlidePayloadDTO.model_validate(command.payload)
        if command.blocks:
            raise ValueError("delete_slide does not accept command extension blocks")
        return
    if command.operation == "reorder_slides":
        if command.deck_id is None:
            raise ValueError("reorder_slides requires envelope deck_id")
        ReorderSlidesPayloadDTO.model_validate(command.payload)
        if command.blocks:
            raise ValueError("reorder_slides does not accept command extension blocks")
        return
    if command.operation == "create_element":
        if command.deck_id is None:
            raise ValueError("create_element requires envelope deck_id")
        if command.session_id is None:
            raise ValueError("create_element requires editor session_id")
        CreateElementPayloadDTO.model_validate(command.payload)
        if command.blocks:
            raise ValueError("create_element does not accept command extension blocks")
        return
    if command.operation == "acquire_lock":
        if command.deck_id is None or command.session_id is None:
            raise ValueError("acquire_lock requires deck and editor session IDs")
        AcquireLockPayloadDTO.model_validate(command.payload)
        if command.blocks:
            raise ValueError("acquire_lock does not accept command extension blocks")
        return
    if command.operation == "release_lock":
        if command.deck_id is None or command.session_id is None:
            raise ValueError("release_lock requires deck and editor session IDs")
        ElementLockPayloadDTO.model_validate(command.payload)
        if command.blocks:
            raise ValueError("release_lock does not accept command extension blocks")
        return
    if command.operation == "update_element":
        if command.deck_id is None or command.session_id is None:
            raise ValueError("update_element requires deck and editor session IDs")
        UpdateElementPayloadDTO.model_validate(command.payload)
        if command.blocks:
            raise ValueError("update_element does not accept command extension blocks")
        return
    if command.operation == "delete_element":
        if command.deck_id is None or command.session_id is None:
            raise ValueError("delete_element requires deck and editor session IDs")
        DeleteElementPayloadDTO.model_validate(command.payload)
        if command.blocks:
            raise ValueError("delete_element does not accept command extension blocks")
        return
    if command.operation == "renew_lock":
        if command.deck_id is None or command.session_id is None:
            raise ValueError("renew_lock requires deck and editor session IDs")
        RenewLockPayloadDTO.model_validate(command.payload)
        if command.blocks:
            raise ValueError("renew_lock does not accept command extension blocks")
        return
    if command.operation == "expire_lock":
        if command.deck_id is None:
            raise ValueError("expire_lock requires envelope deck_id")
        ExpireLockPayloadDTO.model_validate(command.payload)
        if command.blocks:
            raise ValueError("expire_lock does not accept command extension blocks")
        return
    if command.operation == "update_deck_settings":
        if command.deck_id is None:
            raise ValueError("update_deck_settings requires envelope deck_id")
        UpdateDeckSettingsPayloadDTO.model_validate(command.payload)
        if command.blocks:
            raise ValueError("update_deck_settings does not accept command extension blocks")
        return
    if command.operation == "update_slide_settings":
        if command.deck_id is None:
            raise ValueError("update_slide_settings requires envelope deck_id")
        UpdateSlideSettingsPayloadDTO.model_validate(command.payload)
        if command.blocks:
            raise ValueError("update_slide_settings does not accept command extension blocks")
        return
    if command.operation in {"grant_access", "revoke_access"}:
        _validate_access_command(command)
        return
    raise ValueError(f"unsupported committed operation: {command.operation}")
