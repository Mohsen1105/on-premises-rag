// Create vector index for embeddings (Neo4j 5.15+)
CREATE VECTOR INDEX dailyReportEmbeddings IF NOT EXISTS
FOR (d:DailyReport)
ON d.embedding
OPTIONS {
    indexConfig: {
        `vector.dimensions`: 384,
        `vector.similarity_function`: 'cosine'
    }
};

// Load embeddings from CSV (Note: This is tricky with arrays)
// Option 1: Use APOC to load JSON
CALL apoc.load.json('file:///embeddings.json') YIELD value
WITH value
UNWIND keys(value) as key
WITH split(key, '_')[0] as wellcode, 
     split(key, '_')[1] as date,
     value[key] as embedding
MATCH (d:DailyReport {wellcode: wellcode})
WHERE toString(d.date) = date
SET d.embedding = embedding,
    d.needsEmbedding = false
RETURN count(d) as embeddingsUpdated;