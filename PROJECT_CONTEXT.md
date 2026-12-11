# Kontekst projektu: Moustache Markt (Databricks, medallion, seria YouTube)

## Czym jest projekt
To edukacyjna platforma danych na **Databricks** (Unity Catalog, serverless), budowana krok po kroku. Każdy notebook to jeden odcinek serii na YouTube. Autor: Mateusz Wąsalski, licencja MIT.

Fikcyjna firma **Moustache Markt** to sieć sklepów z elektroniką w Nowej Anglii (USA). Jej systemy źródłowe (ERP, CRM, e-commerce, POS) udaje deterministyczny generator w Pythonie (`retail-simulator/simulator`). Generator wrzuca pliki do volume'ów Unity Catalog tak, jak robiłyby to prawdziwe systemy. Platforma przenosi je dalej przez warstwy **bronze → silver → gold**.

Dane źródłowe są **celowo brudne**: cztery formaty plików, pułapki z kodowaniem, feedy CDC, spóźnione dostawy, duplikaty i zmiany schematu. Każdy odcinek rozwiązuje część tych problemów.

Komentarze w kodzie i treść notebooków są po angielsku, bo są przeznaczone dla widzów. Część roboczych komentarzy i notatek jest po polsku.

## Środowisko
- Workspace: `https://dbc-af2fcbef-7d92.cloud.databricks.com` (`databricks.yml`, bundle `moustache_markt_yt`, target `dev`).
- Python 3.12, `uv`, `databricks-connect ~=18.2` (lokalnie przez rozszerzenie VS Code). `pyproject.toml` zawiera ograniczenia zależności zarządzane przez `databricks environments setup-local`.
- Notebooki są uruchamiane z **Git folderu** w Workspace, na compute serverless. `os.getcwd()` wskazuje wtedy root repo.
- Bieżąca gałąź: `01-reading-files`. Względem `main` usunięto na niej CI (`.github/workflows/*`), `docs/ci-cd.md`, `tests/` (testy bootstrapu i symulatora), `retail-simulator/pyproject.toml` i `simulator/__main__.py`. Dodano notebooki 01–03 i 99, `schemas/`, `stuff_for_later/`, `uv.lock` oraz pusty szkielet pakietu `moustache-markt-yt/`.

## Struktura repo
```
00_kickoff.ipynb        jednorazowy setup: bootstrap UC + backfill historii do landing
01_reading_files.ipynb  odc. 1: discovery workspace'u i czytanie surowych plików (w toku)
02_bronze_tables.ipynb  odc. 2: każdy folder w landing -> tabela Delta w bronze (full reload)
03_reality_check.ipynb  odc. 3: audyt typów w bronze (co Spark źle zgadł)
99_reset.ipynb          reset do nagrywania od nowa (drop tabel / czyszczenie landing)
uc_bootstrap.py         idempotentny bootstrap UC (katalogi, schematy, volume'y) z YAML
config/domains/<domena>.yml   jeden plik na branżę: project, generator, environments, source_systems, curated_layers
schemas/*.sql           snapshoty DDL tabel bronze (SHOW CREATE TABLE), wersjonowane w Git
stuff_for_later/metadata_driven_yaml.md   plan: config/sources.yml + jedna funkcja read_source()
generators/__init__.py  rejestr generatorów i wspólny kontrakt CLI
generators/core/        wspólne: RNG z kluczami, chaos, writery, kalendarz US, CLI, pętla dni, cache
generators/retail/      generator retail (dawniej retail-simulator/simulator)
generators/banking/     Moustache Bank (+ copybooki COBOL), generators/energy/ Moustache Power, generators/telco/ Moustache Mobile
jobs/daily_sources.py   nocny job: wczorajsze pliki dla wybranych branż (resources/daily_sources.job.yml)
moustache-markt-yt/     pusty szkielet pakietu uv (na razie nieużywany)
```

## Wiele branż
Użytkownik wybiera branże w widgecie `domains` w `00_kickoff`. Każda branża to osobna fikcyjna firma: własny plik `config/domains/<domena>.yml`, własny generator w `generators/<nazwa>/` i własne katalogi `<project>_sources`, `<project>_dev`, `<project>_prod`. Branże: `retail` (Moustache Markt), `banking` (Moustache Bank), `energy` (Moustache Power) i `telco` (Moustache Mobile). Wspólne elementy generatorów (RNG z kluczami, chaos, writery, kalendarz US, CLI, pętla dni, cache LRU) są w `generators/core/`. Szczegóły formatów i pułapek każdej branży: README. Notebooki 01–03 i 99 mają widget `catalog_prefix`.

## Układ Unity Catalog (retail: `config/domains/retail.yml`, `project: moustache_markt`)
```
moustache_markt_sources            "świat zewnętrzny", pisze tu tylko symulator
└── landing                        volume'y: erp, crm, ecom, pos

moustache_markt_dev / _prod        identyczna struktura
├── bronze_erp, bronze_crm, bronze_ecom, bronze_pos   (source-aligned, jeden schemat na system)
├── silver, gold                   (wspólne dla wszystkich systemów)
└── ops                            volume: checkpoints (Auto Loader state, schema locations)
```
Ścieżki plików: `/Volumes/moustache_markt_sources/landing/<system>/<table>/load_date=YYYY-MM-DD/<plik>`.

## `uc_bootstrap.py`
- `load_config()` czyta YAML przez `yaml.safe_load` i ściśle go waliduje: odrzuca nieznane i brakujące klucze, wymaga niepustych list stringów bez duplikatów oraz wyłapuje pułapkę YAML, w której `no` jest wczytywane jako `False`. Wynik to `PlatformConfig`, czyli frozen dataclass z właściwościami `sources_catalog`, `env_catalog(env)`, `landing_path` i `checkpoints_path(env)`.
- `build_statements()` to czysta funkcja zwracająca uporządkowany DDL z `IF NOT EXISTS` (rodzic przed dzieckiem, domyślnie 24 instrukcje). Każda nazwa przechodzi walidację regexem `^[a-z][a-z0-9_]*$` (ochrona przed SQL injection i literówkami).
- `apply_statements(statements, execute)`: funkcja wykonująca SQL jest wstrzykiwana (`spark.sql` albo stub w testach).
- CLI: `--dry-run`, `--envs dev`, `--config`. Z notebooka wywołuje się to jako `uc_main(["--dry-run"])`. Listę argumentów trzeba podać jawnie, inaczej argparse sięgnie po `sys.argv`.

## Generator retail (`generators/retail`)
- Jest deterministyczny: każdy strumień losowości ma klucz (`make_rng(seed, *key)`), więc wynik nie zależy od kolejności wywołań. Świat (`World`) jest czystą funkcją configu, dlatego dowolny dzień można wygenerować osobno, a ponowne uruchomienie daje identyczne pliki. Horyzont świata: 2025-01-01 .. 2027-12-31.
- Tryby: `backfill --start --end` oraz `daily --date`. Opcje: `--scale` (1.0 ≈ 0.9 GB całej historii), `--systems`, `--seed 42`, `--schema-version v1|v2`, `--type-corruption-rate`, `--parquet-type-drift-rate`.
- Moduły: `world.py` (produkty, ok. 2500; klienci, 40k na start plus nowi; lokalizacje; osie czasu zmian klientów), `erp.py`, `crm.py`, `ecom.py`, `pos.py`, `chaos.py`, `calendar_us.py` (zamknięcia sklepów: Wielkanoc, Thanksgiving, Boże Narodzenie; strefa US Eastern; sezonowość; Black Week), `reference_data.py`, `writers.py` (Parquet przez pyarrow, CSV, JSON i JSONL, pojedynczy zapis na plik, bo FUSE volume'ów nie obsługuje append).

| System | Tabela | Format v1 | Pułapki |
|---|---|---|---|
| ERP | `category`, `product`, `location` | Parquet, codzienny pełny snapshot, typowany | Tryb daily: czasem `standard_cost` przychodzi jako tekst (type drift) |
| CRM | `customer_cdc` | JSON Lines, CDC | Snapshot startowy 2025-01-01, potem `_op` = I/U/D. Brudne e-maile, telefony w 5 formatach, `_commit_ts` jako string |
| E-com | `orders` | jedna tablica JSON na dzień (wymaga `multiLine=true`) | Zagnieżdżone `items` (array<struct>), `delivery`, `payment`. Kwoty jako DOUBLE. W eksporcie tylko ostatnia wersja zamówienia z danego dnia |
| POS | `receipt_line` | CSV, `\|`, cp1252, CRLF | Kwoty z separatorem tysięcy (`1,299.99`), czas lokalny 12h bez offsetu (`03/14/2025 07:22:33 PM`). Brak pliku, gdy wszystkie sklepy są zamknięte |

**Warstwa chaosu:** duplikaty w pliku (0.2%), spóźnione dostawy 1–2 dni (1%), brudne wartości (3%: warianty marek, błędne EIN, brudne e-maile, nieznane EAN-y), znaki akcentowane i ™ (żeby wyszły błędy cp1252 vs UTF-8). Liczby jako tekst (`"$ 123"`, `"N/A"`, `""`) i type drift w Parquet występują **tylko w trybie daily**. Backfill ich celowo nie ma, żeby inferencja schematu na historii nie rozszerzyła kolumn do STRING.

**Schema v2** symuluje zmiany po stronie źródeł:
- ERP: `tax_rate` 0.0625 → 6.25 (ten sam typ, inne znaczenie), `weight_lb` → `weight_oz`, nowa kolumna `energy_star`.
- CRM: `_op` w stylu Debezium (`c/u/d/r`), `phone` jako struct, nowa kolumna `preferred_store_code`.
- E-com: JSON Lines (przy `multiLine=true` przeczyta się tylko pierwsze zamówienie), timestampy w epoch millis, `MARKETPLACE` → `AMAZON`, `shipping_fee` → `fee`.
- POS: nowy dostawca, osobny plik na sklep i dzień, UTF-8, separator `,`, ISO z offsetem, zmienione nazwy i kolejność kolumn, `tax_rate` liczbowo zamiast litery `tax_code`, nowa kolumna `promo_code`.

## Notebooki: stan odcinków
**00_kickoff** (gotowy). Kroki:
1. Parametry: `BACKFILL_START=2025-01-01`, obecnie `BACKFILL_END=2025-01-30`, `SCALE=1.0`, `FORCE_BACKFILL=False`.
2. Dodanie ścieżek repo i symulatora do `sys.path`, `load_config()`.
3. Dry-run SQL.
4. Bootstrap.
5. Weryfikacja UC.
6. Smoke test zapisu Parquet do `<dev>.ops.checkpoints/_smoke` (sprzątany w `finally`).
7. Backfill (pomijany, jeśli landing ma już pliki).
8. Podsumowanie plików i MB dla każdej tabeli.

**01_reading_files** (w toku, to jest bieżąca gałąź):
- Discovery przez `system.information_schema` (catalogs, schemata z LEFT JOIN do tables, volumes) z parametrami nazwanymi (`:prefix`, `args=`) i `startswith()` zamiast `LIKE`, bo `_` w `LIKE` jest wildcardem. Wyniki trafiają przez `collect()` do list `CATALOGS`, `SCHEMAS`, `VOLUMES` i `DATA_VOLUMES`.
- Listowanie przez `dbutils.fs.ls`, bo działa też z Databricks Connect.
- Roboczy, polskojęzyczny blok liczy rozszerzenia plików w każdym volume i folderze. Skanuje równolegle (`os.scandir` + `ThreadPoolExecutor`) i ma zahardkodowany `CATALOG`.
- `FORMATS` dict (nieużywany).
- Readery `read_csv` / `read_json` (multiLine) / `read_jsonl` / `read_parquet` i słownik `READERS` wybierający reader po rozszerzeniu. `read_all_files()` pokazuje 10 wierszy z pierwszego pliku każdego folderu.
- Na końcu notebooka są puste komórki.

**02_bronze_tables:** każdy folder w landing staje się tabelą `moustache_markt_dev.bronze_<system>.<folder>`. Notebook:
- czyta cały folder (Spark sam wykrywa partycję `load_date`),
- dodaje kolumny `_source_file` (`_metadata.file_path`) i `_ingested_at`,
- zapisuje przez `mode("overwrite")` z `overwriteSchema`. To full reload, Auto Loader będzie później.

Readery są skopiowane z 01. Zostały śmieci testowe: tabela `moustache_markt_dev.default.customer_cdc_test` i kilka pustych komórek.

**03_reality_check:** audyt typów w bronze:
- pivot typów przez `information_schema.columns`,
- zapis DDL do `schemas/*.sql` jako snapshot w Git,
- `string_column_report()`: dla każdej kolumny STRING procent wartości przechodzących `try_cast` do int, decimal, date, timestamp i boolean (agregacja w jednym przebiegu), z kolumnami `suggestion` i `almost`,
- `bad_values()`: najczęstsze wartości, które się nie castują,
- lista kolumn DOUBLE/FLOAT (pieniądze powinny być DECIMAL) i `printSchema` dla kolumn zagnieżdżonych,
- pusta tabela „Findings”, która ma się stać regułami dla silver.

**99_reset:** `DROP_TABLES` czyści tabele i volume'y w `<project>_<env>`, `CLEAR_LANDING` czyści pliki w landing. Nic nie jest usuwane bez `CONFIRM=True`, a `assert ENV != "prod"` blokuje produkcję. Katalogi, schematy i volume'y nigdy nie są usuwane.

## Bieżący stan bronze (ze `schemas/`)
- **ERP:** poprawne typy z Parquet (DECIMAL, DATE, TIMESTAMP).
- **CRM:** prawie wszystko STRING (daty i `_commit_ts` jako string), boolean dla `is_anonymized` i `marketing_consent`.
- **E-com:** STRING dla timestampów, DOUBLE dla kwot, struktury i tablice zagnieżdżone.
- **POS:** wszystkie kolumny STRING (CSV bez `inferSchema`).

Każda tabela ma dodatkowo `load_date DATE`, `_source_file` i `_ingested_at`.

## Znane długi i plany
- Readery są zduplikowane między 01 i 02, a reader jest wybierany po rozszerzeniu pliku. Plan w `stuff_for_later/metadata_driven_yaml.md`:
  - dodać `config/sources.yml` z polami `format` i `options` dla każdego systemu (np. pos: csv, `sep: "|"`, `encoding: cp1252`; ecom: json, `multiLine: true`),
  - zastąpić cztery readery jedną funkcją `read_source(system, path)` = `spark.read.format(...).options(...).load(...)`,
  - podpiąć ją w 01 i 02.

  Później ten sam plik może trzymać `target`/`load_mode`, `schema_hints` (Auto Loader), `primary_key`/`cdc_column` (MERGE w silver) i `expectations` (DQ). Do tego check „folder w landing, którego nie ma w configu”.
- Kolejne kroki serii: Auto Loader (checkpointy w `ops.checkpoints`), silver (typowanie na podstawie raportu z 03, deduplikacja, CDC MERGE dla CRM, parsowanie formatów POS), obsługa `daily` i schema v2, potem gold.
- 01, 02 i 03 biorą prefiks z widgetu `catalog_prefix`, ale `ENV = "dev"` jest nadal zahardkodowane.
- Kod notebooków jest pisany dydaktycznie, z gęstymi komentarzami wyjaśniającymi „dlaczego”. Nowy kod powinien trzymać ten sam styl.
