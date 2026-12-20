// Export summaries to generate embeddings
CALL apoc.export.csv.query(
    "MATCH (d:DailyReport) 
     WHERE d.needsEmbedding = true
     RETURN d.wellcode as wellcode, 
            d.date as date, 
            d.summary as summary
     ORDER BY d.wellcode, d.date",
    'summaries_for_embedding.csv',
    {}
);