"""Pydantic v2 request and response schemas for the companion API."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field

FormType = Literal["letter", "email", "playlist", "note", "prose"]
SenderCertainty = Literal[
    "unknown",
    "attributed_in_text",
    "independently_corroborated",
    "contested",
    "deliberately_unknown",
]
DeliveryStatus = Literal[
    "unknown",
    "delivered",
    "sent_unconfirmed",
    "unsent_draft",
    "private_only",
    "delayed",
    "lost",
    "shared_playlist",
]
ChronologyUncertainty = Literal["exact", "approximate", "unknown", "relative_only"]
EpistemicLayer = Literal["manuscript", "author_intention", "real_world_research", "rejected_draft"]
PlaceTimeMode = Literal["unspecified", "remembered_past", "present_lived", "historical_claim_needs_source"]
TrackStatus = Literal["present", "missing_gap", "deliberate_repeat"]
ConnectionAction = Literal["pin", "dismiss", "try", "accept"]
PreferenceAction = Literal["confirm", "narrow", "contradict", "undo", "erase"]


class ProjectCreate(BaseModel):
    name: str


class ChapterCreate(BaseModel):
    title: str = ""
    author_notes: str = ""
    reader_order: int | None = None


class ChapterUpdate(BaseModel):
    title: str | None = None
    author_notes: str | None = None
    is_active: bool | None = None


class ReorderRequest(BaseModel):
    ordered_ids: list[str]
    chapter_id: str | None = None


class PieceReorderItem(BaseModel):
    piece_id: str
    chapter_id: str
    piece_order: int


class PieceReorderRequest(BaseModel):
    items: list[PieceReorderItem]


class PlaylistTrackInput(BaseModel):
    track_entry_id: str | None = None
    position: int | None = None
    title: str
    artist: str = ""
    annotation: str = ""
    status: TrackStatus = "present"


class PieceCreate(BaseModel):
    chapter_id: str
    form: FormType = "prose"
    title: str = ""
    body: str = ""
    piece_order: int | None = None
    displayed_sender: str | None = None
    sender_certainty: SenderCertainty = "unknown"
    authorship_evidence: str | None = None
    addressee: str | None = None
    viewpoint: str | None = None
    city: str | None = None
    subject: str | None = None
    thread_id: str | None = None
    reply_to_piece_id: str | None = None
    delivery_status: DeliveryStatus = "unknown"
    disclosure_route: str | None = None
    event_time_label: str | None = None
    event_sort_key: float | None = None
    written_time_label: str | None = None
    written_sort_key: float | None = None
    received_time_label: str | None = None
    received_sort_key: float | None = None
    chronology_uncertainty: ChronologyUncertainty = "unknown"
    chronology_note: str | None = None
    epistemic_layer: EpistemicLayer = "manuscript"
    place_time_mode: PlaceTimeMode = "unspecified"
    historical_source_note: str | None = None
    intentional_error_note: str | None = None
    recipient_heard_version: int | None = None
    tracks: list[PlaylistTrackInput] | None = None


class PieceUpdate(BaseModel):
    chapter_id: str | None = None
    form: FormType | None = None
    title: str | None = None
    body: str | None = None
    displayed_sender: str | None = None
    sender_certainty: SenderCertainty | None = None
    authorship_evidence: str | None = None
    addressee: str | None = None
    viewpoint: str | None = None
    city: str | None = None
    subject: str | None = None
    thread_id: str | None = None
    reply_to_piece_id: str | None = None
    delivery_status: DeliveryStatus | None = None
    disclosure_route: str | None = None
    event_time_label: str | None = None
    event_sort_key: float | None = None
    written_time_label: str | None = None
    written_sort_key: float | None = None
    received_time_label: str | None = None
    received_sort_key: float | None = None
    chronology_uncertainty: ChronologyUncertainty | None = None
    chronology_note: str | None = None
    epistemic_layer: EpistemicLayer | None = None
    place_time_mode: PlaceTimeMode | None = None
    historical_source_note: str | None = None
    intentional_error_note: str | None = None
    recipient_heard_version: int | None = None


class CheckpointRequest(BaseModel):
    note: str = ""
    body: str | None = None


class PlaylistUpdateRequest(BaseModel):
    tracks: list[PlaylistTrackInput]
    recipient_heard_version: int | None = None
    checkpoint_note: str = ""


class PerspectiveRequest(BaseModel):
    perspective: str
    respect_reader_order: bool = True


class ReplyDraftRequest(BaseModel):
    perspective: str
    guidance: str = ""


class ReplyAcceptRequest(BaseModel):
    chapter_id: str | None = None
    title: str | None = None
    form: FormType | None = None


class SurpriseRequest(BaseModel):
    method: Literal["structural_narrative", "similarity_baseline"] = "structural_narrative"
    exclude_target_ids: list[str] = Field(default_factory=list)


class BlindCompareRequest(BaseModel):
    seed: int | None = None


class ConnectionActionRequest(BaseModel):
    action: ConnectionAction


class LearningSettingsUpdate(BaseModel):
    personalization_enabled: bool | None = None
    llm_enabled: bool | None = None
    llm_endpoint: str | None = None
    llm_model: str | None = None


class CompareWordingsRequest(BaseModel):
    piece_id: str
    wording_a: str
    wording_b: str
    force_disabled: bool = False


class PreferenceActionRequest(BaseModel):
    action: PreferenceAction
    note: str = ""
    scope_correspondent: str | None = None
    scope_form: str | None = None


class ImportJsonRequest(BaseModel):
    payload: dict[str, Any]
    target_project: str | None = None
    replace_existing: bool = False
