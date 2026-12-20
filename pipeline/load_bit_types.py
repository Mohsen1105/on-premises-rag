"""Load or refresh BitType lookup names without reloading the full graph."""

from graph_rag.config import get_settings
from graph_rag.neo4j_client import get_driver
from pipeline.load_graph import DEFAULT_IMPORT_DIR, denormalize_bit_names, load_bit_type_lookup, setup_schema


def main() -> None:
    get_settings()
    driver = get_driver()
    setup_schema(driver)
    count = load_bit_type_lookup(driver, DEFAULT_IMPORT_DIR, batch_size=500)
    if count:
        denormalize_bit_names(driver)
        print(f"Loaded {count} bit type names and updated BitRecord nodes.")
    else:
        print(
            "No bit_types.csv found. Export it from your RDBMS:\n"
            "  python -m pipeline.extract_from_rdbms\n"
            "Then re-run this command."
        )


if __name__ == "__main__":
    main()
