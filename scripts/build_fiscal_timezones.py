"""Reproduce la instantánea fiscal desde archivos de fuentes fijadas, sin red.

Uso: python scripts/build_fiscal_timezones.py --sat-dir DIR --sep-dir DIR --output FILE
DIR SAT contiene cfdi_40_codigos_postales.sql y cfdi_40_municipios.sql; el
directorio SEP contiene los CSV por estado del espejo identificado en docs.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import unicodedata

SAT_HASHES = {'cfdi_40_codigos_postales.sql': 'c4dfcd2d860c526811b458d2b019cf049a80b8a4',
              'cfdi_40_municipios.sql': '627cd83296a2556a5fce17998e303f68aa18d0fc'}
SEP = {'coahuila': ('COA', 'ee5eb4a6e2392d654e9aff013b66f339886c3e2d'),
       'nuevo-leon': ('NLE', '80ef667a31ff69ae8bca3c5995b59507e23dd899'),
       'tamaulipas': ('TAM', 'ba5636400408832d25a2e12cc5bbc9394b36ea88'),
       'nayarit': ('NAY', 'c337d0c9126a1628f9955b17444cec752fdaae37'),
       'chihuahua': ('CHH', '3cbd9c81cea45dc5de4c31117d19d8074be3ba61')}
ZONES = ['America/Mexico_City', 'America/Cancun', 'America/Hermosillo',
         'America/Mazatlan', 'America/Tijuana', 'America/Ciudad_Juarez',
         'America/Ojinaga', 'America/Matamoros']
FRONTIER = {
    'CHH': {**dict.fromkeys(('JANOS', 'ASCENSION', 'JUAREZ', 'PRAXEDIS G. GUERRERO', 'GUADALUPE'), ZONES[5]),
            **dict.fromkeys(('COYAME DEL SOTOL', 'OJINAGA', 'MANUEL BENAVIDES'), ZONES[6])},
    'COA': dict.fromkeys(('ACUNA', 'ALLENDE', 'GUERRERO', 'HIDALGO', 'JIMENEZ', 'MORELOS',
                          'NAVA', 'OCAMPO', 'PIEDRAS NEGRAS', 'VILLA UNION', 'ZARAGOZA'), ZONES[7]),
    'NLE': {'ANAHUAC': ZONES[7]},
    'TAM': dict.fromkeys(('NUEVO LAREDO', 'GUERRERO', 'MIER', 'MIGUEL ALEMAN', 'CAMARGO',
                          'GUSTAVO DIAZ ORDAZ', 'REYNOSA', 'RIO BRAVO', 'VALLE HERMOSO', 'MATAMOROS'), ZONES[7]),
}


def checked(path, expected):
    data = path.read_bytes()
    header = f'blob {len(data)}\0'.encode('ascii')
    if hashlib.sha1(header + data).hexdigest() != expected:
        raise ValueError(f'El contenido de {path} no coincide con la fuente fijada')
    return data.decode('utf-8-sig')


def normalize(value):
    return ''.join(c for c in unicodedata.normalize('NFD', value.upper().strip())
                   if unicodedata.category(c) != 'Mn')


def legal_zone(state, municipality):
    name = normalize(municipality)
    if state == 'NAY':
        return ZONES[0] if name == 'BAHIA DE BANDERAS' else ZONES[3]
    return FRONTIER.get(state, {}).get(name, ZONES[0])


def sql_rows(text, table):
    prefix = f'INSERT INTO {table} VALUES('
    for line in text.splitlines():
        if line.startswith(prefix) and line.endswith(');'):
            yield next(csv.reader([line[len(prefix):-2]], quotechar="'"))


def build(postal_sql, municipal_sql, sep_data):
    municipalities = {(r[1], r[0]): r[2] for r in sql_rows(municipal_sql, 'cfdi_40_municipios')}
    zip_zones = {}
    for name, (state, _) in SEP.items():
        for row in csv.DictReader(sep_data[name].splitlines()):
            cp, municipality = row['codigo_postal'], row['municipio']
            if len(cp) != 5 or not cp.isascii() or not cp.isdigit() or not municipality:
                continue
            zip_zones.setdefault(cp, set()).add(legal_zone(state, municipality))
    accepted = []
    unresolved = 0
    for row in sql_rows(postal_sql, 'cfdi_40_codigos_postales'):
        cp, state, code, start, end, label = row[0], row[1], row[2], row[5], row[6], row[7]
        zone = None
        if state in {'CHH', 'COA', 'TAM', 'NLE', 'NAY'}:
            candidates = set(zip_zones.get(cp, set()))
            if (state, code) in municipalities:
                candidates.add(legal_zone(state, municipalities[(state, code)]))
            if len(candidates) == 1:
                zone = next(iter(candidates))
            elif not candidates and state != 'CHH':
                zone = {'Tiempo del Centro': ZONES[0], 'Tiempo del Centro en Frontera': ZONES[7],
                        'Tiempo del Pacífico': ZONES[3]}.get(label)
        else:
            zone = {'Tiempo del Centro': ZONES[0], 'Tiempo del Sureste': ZONES[1],
                    'Tiempo del Pacífico': ZONES[2] if state == 'SON' else ZONES[3],
                    'Tiempo del Noroeste': ZONES[4], 'Tiempo del Centro en Frontera': ZONES[7]}.get(label)
        if not zone or end:
            unresolved += 1
            continue
        accepted.append((int(cp), ZONES.index(zone), start))
    ranges = []
    for cp, zone, start in sorted(accepted):
        if ranges and ranges[-1][1] + 1 == cp and ranges[-1][2:] == [zone, start]:
            ranges[-1][1] = cp
        else:
            ranges.append([cp, cp, zone, start])
    result = {'version': '2026-12-04',
              'description': 'Zonas fiscales derivadas de catálogos SAT y SEPOMEX contrastados con Ley de Husos Horarios; CP no resueltos omitidos.',
              'zones': ZONES, 'ranges': ranges}
    return result, len(accepted), unresolved


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--sat-dir', type=Path, required=True)
    parser.add_argument('--sep-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    sat = {name: checked(args.sat_dir / name, sha) for name, sha in SAT_HASHES.items()}
    sep = {name: checked(args.sep_dir / f'{name}.csv', sha) for name, (_, sha) in SEP.items()}
    result, accepted, unresolved = build(sat['cfdi_40_codigos_postales.sql'], sat['cfdi_40_municipios.sql'], sep)
    args.output.write_text(json.dumps(result, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8')
    print(f'{accepted} códigos aceptados; {unresolved} sin zona inequívoca; {len(result["ranges"])} rangos')


if __name__ == '__main__':
    main()
