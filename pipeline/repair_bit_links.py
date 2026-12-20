"""One-off repair for USED_BIT edges pointing at DailyReport instead of BitRecord."""

from pipeline.load_graph import repair_bit_relationships
from graph_rag.neo4j_client import get_driver


def main() -> None:
    repair_bit_relationships(get_driver())
    print("Bit relationship repair complete.")


if __name__ == "__main__":
    main()
