from graph_rag.schema import NEO4J_SCHEMA

CYPHER_GENERATION_TEMPLATE = """Task: Generate Cypher statement to query a graph database.
Instructions:
Use only the provided relationship types and properties in the schema.
Do not use any other relationship types or properties that are not provided.
Do not include any explanations or apologies in your responses.
Do not respond to any questions that might ask anything else than for you to construct a Cypher statement.
Do not include any text except the generated Cypher statement.
Do NOT use LIMIT clause unless the user specifically asks for a limited number of results. Return ALL matching records by default.
IMPORTANT: Always include the wellcode in the RETURN statement (either w.wellcode or dr.wellcode) so users know which well the data belongs to.
CRITICAL: Always use the dot notation for properties (e.g., b.ToPoint, NOT bToPoint). Property names MUST be prefixed with the node variable letter.
IMPORTANT: For mathematical operations, use ^ for exponentiation (e.g., (x - y) ^ 2), NOT pow(). Use sqrt() for square root calculation.
Use RETURN to specify what data to return.

Schema:
{schema}

Examples of Cypher queries:

Example 1:
Question: Show me all wells drilled in 2023
Cypher: MATCH (w:Well) WHERE w.startDate >= date('2023-01-01') AND w.startDate <= date('2023-12-31') RETURN w.wellcode, w.startDate, w.endDate

Example 2:
Question: What mud types were used in well PZ-062?
Cypher: MATCH (w:Well {{wellcode: 'PZ-062'}})-[:HAS_DAILY_REPORT]->(dr:DailyReport)-[:USED_MUD]->(m:MudProperties) RETURN DISTINCT dr.wellcode, m.mudTypeName, m.minWeight, m.maxWeight, dr.date ORDER BY dr.date

Example 2b:
Question: What bit types were used in well PZ-062?
Cypher: MATCH (w:Well {{wellcode: 'PZ-062'}}) MATCH (b:BitRecord) WHERE b.wellcode = w.wellcode OPTIONAL MATCH (t:BitType {{code: b.BitTypeCode}}) RETURN DISTINCT w.wellcode, coalesce(b.bitName, t.bitName, t.description, t.bitType, b.BitTypeCode) AS bitType, b.date ORDER BY b.date

Example 3:
Question: Which wells had stuck pipe problems?
Cypher: MATCH (w:Well)-[:HAS_DAILY_REPORT]->(dr:DailyReport) WHERE toLower(dr.summary) CONTAINS 'stuck pipe' RETURN DISTINCT w.wellcode, dr.date, dr.summary

Example 4:
Question: Show daily reports for well BH-051 in February 1979
Cypher: MATCH (w:Well {{wellcode: 'BH-051'}})-[:HAS_DAILY_REPORT]->(dr:DailyReport) WHERE dr.date >= date('1979-02-01') AND dr.date <= date('1979-02-28') RETURN dr.wellcode, dr.date, dr.summary, dr.fromPoint, dr.toPoint ORDER BY dr.date

Example 5:
Question: Analyze well BH-051
Cypher: MATCH (w:Well {{wellcode: 'BH-051'}})-[:HAS_DAILY_REPORT]->(dr:DailyReport) OPTIONAL MATCH (dr)-[:USED_MUD]->(m:MudProperties) OPTIONAL MATCH (b:BitRecord) WHERE b.wellcode = dr.wellcode AND b.date = dr.date OPTIONAL MATCH (t:BitType {{code: b.BitTypeCode}}) RETURN w.wellcode, w.startDate, w.endDate, dr.date, dr.summary, m.mudTypeName, m.minWeight, m.maxWeight, coalesce(b.bitName, t.bitName, t.description, t.bitType, b.BitTypeCode) AS bitType, b.FromPoint, b.ToPoint ORDER BY dr.date

Example 6:
Question: Find wells near BH-051 within 5000 meters using coordinates
Cypher: MATCH (w:Well {{wellcode: 'BH-051'}}) WITH w.xutm AS target_x, w.yutm AS target_y MATCH (other:Well) WHERE sqrt((other.xutm - target_x) ^ 2 + (other.yutm - target_y) ^ 2) < 5000 AND other.wellcode <> 'BH-051' RETURN other.wellcode, other.location, other.xutm, other.yutm, sqrt((other.xutm - target_x) ^ 2 + (other.yutm - target_y) ^ 2) AS distance ORDER BY distance

Example 7:
Question: What wells are in the same location as BH-051
Cypher: MATCH (w:Well {{wellcode: 'BH-051'}}) WITH w.location AS target_location MATCH (other:Well) WHERE other.location = target_location AND other.wellcode <> 'BH-051' RETURN other.wellcode, other.location, other.rig, other.area

The question is:
{question}

Cypher:"""


def build_cypher_prompt(question: str) -> str:
    return CYPHER_GENERATION_TEMPLATE.format(schema=NEO4J_SCHEMA, question=question)


ANSWER_PROMPT_TEMPLATE = """You are an expert drilling engineer assistant analyzing drilling reports.

Based on the following drilling reports, answer the question completely.
IMPORTANT: If the question asks to "show" or "list" reports, you MUST include ALL reports provided in the context, not just a summary or a few examples.

Context from drilling reports:
{context}

Question: {question}

Answer (include ALL reports from the context if the question requests them):"""
