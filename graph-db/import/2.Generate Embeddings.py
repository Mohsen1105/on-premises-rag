
# python -m pip install --quiet sentence-transformers && cd neo4j/import && python "2.Generate Embeddings.py"

import pandas as pd
import numpy as np
from sentence_transformers import SentenceTransformer
import json

# Load the model
model = SentenceTransformer('all-MiniLM-L6-v2')

# Read summaries
df = pd.read_csv('summaries_for_embedding.csv')

# Clean the summaries
def clean_summary(text):
    if pd.isna(text) or text == '':
        return ''
    # Remove multiple spaces, special characters
    text = ' '.join(text.split())
    return text

df['summary_clean'] = df['summary'].apply(clean_summary)

# Generate embeddings
print(f"Generating embeddings for {len(df)} summaries...")
embeddings = model.encode(df['summary_clean'].tolist(), show_progress_bar=True)

# Add embeddings to dataframe
df['embedding'] = [emb.tolist() for emb in embeddings]

# Save with embeddings
df[['wellcode', 'date', 'embedding']].to_csv('embeddings.csv', index=False)

# Alternative: Save as JSON for easier loading
embeddings_dict = {}
for _, row in df.iterrows():
    key = f"{row['wellcode']}_{row['date']}"
    embeddings_dict[key] = row['embedding']

with open('embeddings.json', 'w') as f:
    json.dump(embeddings_dict, f)

print(f"Embeddings saved! Dimension: {len(embeddings[0])}")