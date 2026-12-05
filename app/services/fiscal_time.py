"""Hora civil de emisión por CP, sin depender de la zona del servidor.

El catálogo es una instantánea verificable; un CP desconocido o ambiguo
detiene la generación de documentos antes de contactar al PAC.
"""
from bisect import bisect_right
from datetime import datetime, timezone
from functools import lru_cache
from importlib import resources
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo


class FiscalTimeError(ValueError):
    pass


@lru_cache(maxsize=1)
def _catalog():
    path = Path(__file__).resolve().parents[1] / 'data' / 'fiscal_timezones_mx.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        ranges = data['ranges']
        starts = [row[0] for row in ranges]
        if not ranges or starts != sorted(starts) or len(starts) != len(set(starts)):
            raise ValueError('catálogo inválido')
        return data, starts
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise FiscalTimeError('El catálogo de zonas fiscales no está disponible') from exc


@lru_cache(maxsize=16)
def _zone(name):
    try:
        # Usar siempre la versión fijada de tzdata, no la del servidor.
        path = resources.files('tzdata.zoneinfo').joinpath(*name.split('/'))
        with path.open('rb') as zone_file:
            return ZoneInfo.from_file(zone_file, key=name)
    except (OSError, ModuleNotFoundError, ValueError) as exc:
        raise FiscalTimeError('No está disponible la base de horarios fiscales') from exc


def zone_name(postal_code):
    if not isinstance(postal_code, str) or not re.fullmatch(r'[0-9]{5}', postal_code):
        raise FiscalTimeError('Captura un código postal de expedición válido de cinco dígitos')
    data, starts = _catalog()
    number = int(postal_code)
    position = bisect_right(starts, number) - 1
    if position < 0 or number > data['ranges'][position][1]:
        raise FiscalTimeError('No se pudo determinar con certeza la zona del código postal de expedición '+postal_code)
    return data['zones'][data['ranges'][position][2]]


def local_time(postal_code, instant=None):
    instant = instant or datetime.now(timezone.utc)
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise FiscalTimeError('El instante de emisión requiere zona horaria explícita')
    return instant.astimezone(_zone(zone_name(postal_code)))


def local_wall_time_to_utc(postal_code, wall):
    """No adivinar ante una hora inexistente o repetida en cambio estacional."""
    if wall.tzinfo is not None:
        raise FiscalTimeError('La fecha fiscal del XML debe ser una hora local sin desplazamiento')
    zone = _zone(zone_name(postal_code))
    candidates = set()
    for fold in (0, 1):
        candidate = wall.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc)
        if candidate.astimezone(zone).replace(tzinfo=None) == wall:
            candidates.add(candidate)
    if len(candidates) != 1:
        raise FiscalTimeError('La hora fiscal es ambigua o inexistente por el cambio de horario; requiere revisión')
    return candidates.pop()


def prepared_wall_time_matches(postal_code, wall, recorded_at, *, tolerance_seconds=120):
    """Contrasta el XML con el instante de su acto de preparación verificable."""
    if wall.tzinfo is not None or recorded_at.tzinfo is None or recorded_at.utcoffset() is None:
        raise FiscalTimeError('La evidencia de la hora de preparación es inválida')
    zone = _zone(zone_name(postal_code))
    recorded_at = recorded_at.astimezone(timezone.utc)
    for fold in (0, 1):
        candidate = wall.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc)
        if (candidate.astimezone(zone).replace(tzinfo=None) == wall
                and abs((recorded_at - candidate).total_seconds()) <= tolerance_seconds):
            return True
    return False
