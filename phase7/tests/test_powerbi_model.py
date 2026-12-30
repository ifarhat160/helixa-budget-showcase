"""Step 2: the Power BI model script (TMDL) and the theme."""
import json
import re

import duckdb
import pytest

from helixa_cockpit.powerbi_model import MEASURES, RELATIONSHIPS, SORT_BY, build, build_script, read_schema


@pytest.fixture(scope="module")
def model(powerbi_data, tmp_path_factory):
    out = tmp_path_factory.mktemp("powerbi")
    tmdl, theme, schema = build(data_dir=powerbi_data, out_dir=out)
    return tmdl.read_text(encoding="utf-8"), json.loads(theme.read_text(encoding="utf-8")), schema


def columns(schema):
    return {(table, column) for table, cols in schema.items() for column, _ in cols}


def test_script_shape(model, powerbi_data):
    script, _, schema = model
    assert script.startswith("createOrReplace\n")
    assert f'expression DataFolder = "{powerbi_data.resolve()}"' in script
    for table in schema:
        assert f"\ttable {table}\n" in script
        assert f'File.Contents(DataFolder & "\\{table}.parquet")' in script
    assert script.count("\n\tcolumn ") == 0                    # columns sit inside their table (2 tabs)
    assert script.count("\n\t\tcolumn ") == sum(len(c) for c in schema.values())
    assert script.count("\n\trelationship ") == len(RELATIONSHIPS)
    assert script.count("\n\t\tmeasure ") == len(MEASURES)
    assert "    " not in script.replace("    Source", "")     # TMDL indentation = tabs only


def test_relationships_point_to_unique_keys(model, powerbi_data):
    _, _, schema = model
    cols = columns(schema)
    with duckdb.connect() as con:
        for fact, fcol, dim, dcol in RELATIONSHIPS:
            assert (fact, fcol) in cols and (dim, dcol) in cols
            path = (powerbi_data / f"{dim}.parquet").as_posix()
            total, distinct = con.execute(
                f"SELECT COUNT(*), COUNT(DISTINCT {dcol}) FROM read_parquet('{path}')").fetchone()
            assert total == distinct, f"{dim}.{dcol} is not unique"
            fpath = (powerbi_data / f"{fact}.parquet").as_posix()
            missing = con.execute(
                f"SELECT COUNT(*) FROM read_parquet('{fpath}') f WHERE f.{fcol} IS NOT NULL AND f.{fcol} NOT IN "
                f"(SELECT {dcol} FROM read_parquet('{path}'))").fetchone()[0]
            assert missing == 0, f"{fact}.{fcol}: {missing} values not in {dim}"


def test_one_path_between_tables(model):
    """No dimension-to-dimension link: every relationship goes from a fact to a dimension."""
    assert all(f.startswith("fact_") and d.startswith("dim_") for f, _, d, _ in RELATIONSHIPS)
    assert len({(f, d) for f, _, d, _ in RELATIONSHIPS}) == len(RELATIONSHIPS)


def test_sort_columns_exist(model):
    _, _, schema = model
    cols = columns(schema)
    for (table, column), by in SORT_BY.items():
        assert (table, column) in cols and (table, by) in cols


def test_measures_reference_real_columns_and_measures(model):
    _, _, schema = model
    cols = columns(schema)
    names = {m[1] for m in MEASURES}
    assert len(names) == len(MEASURES)
    for _, name, dax, _, _ in MEASURES:
        for table, column in re.findall(r"(\w+)\[(\w+)\]", dax):
            assert (table, column) in cols, f"{name}: {table}[{column}]"
        for ref in re.findall(r"(?<![\w\]])\[([^\]]+)\]", dax):
            assert ref in names, f"{name}: measure [{ref}] unknown"
        assert dax.count("(") == dax.count(")"), name


def test_theme(model):
    _, theme, _ = model
    assert theme["good"] == "#257de0" and theme["bad"] == "#ec4647"
    assert len(theme["dataColors"]) == 8


def test_unknown_type_is_refused():
    with pytest.raises(ValueError, match="not supported"):
        build_script({"dim_date": [("x", "HUGEINT")]}, "C:\\data")


def test_missing_export_is_explained(tmp_path):
    with pytest.raises(FileNotFoundError, match="Run step 1 first"):
        read_schema(tmp_path)
