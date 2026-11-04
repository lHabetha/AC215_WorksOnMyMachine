-- Examples taken from earlier results (places.source = 'results'): find_examples(source="results") copies the checked
-- yes results of a search in the same chat into a search as examples, with a copy of their labels in that search
-- (src/agents/earthgrep_agents/v2/tools/find_examples.py). 0004 named the inline CHECK places_source_check.

ALTER TABLE places DROP CONSTRAINT IF EXISTS places_source_check;
ALTER TABLE places ADD CONSTRAINT places_source_check CHECK (source IN ('osm', 'wikidata', 'places', 'results', 'search'));
