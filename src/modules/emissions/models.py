from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import ClassVar

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from src.infra.db_handler import DbRow
from src.modules.arts.models import LabelArt


class EmissionSuspectedFormData(BaseModel):
    opened_at: datetime | None
    id_event: int | None
    emission_at: datetime | None
    municipality: str | None


class EmissionSuspected:
    opened_at: datetime | None
    id_event: int | None
    emission_at: datetime | None
    municipality_code: int | None
    location_description: str | None
    latitude: float | None  
    longitude: float | None 
    id_entity: int | None
    identity_code: int | None
    is_interferent: bool | None
    ute_code: int | None
    status_code: int | None
    notes: str | None

