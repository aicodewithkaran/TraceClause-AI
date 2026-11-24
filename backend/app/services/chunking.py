import re
from typing import List, Dict

class ChunkingEngine:
    """
    Dynamic Semantic Contract Chunker.
    Dynamically scales target and maximum chunk sizes on-the-go based on total document volume,
    preserving full structural and legal section context without creating hundreds of fragmented clauses.
    """

    # Section-level regex matching major contract divisions without fragmenting internal sub-bullets
    SECTION_PATTERN = re.compile(
        r'(?=\n(?:SECTION|Section|ARTICLE|Article|CLAUSE|Clause|EXHIBIT|Exhibit|SCHEDULE|Schedule|APPENDIX|Appendix|ATTACHMENT|Attachment|ADDENDUM|Addendum|\d+\.\s+[A-Z]))',
        re.MULTILINE
    )

    @classmethod
    def split_into_clauses(cls, text: str) -> List[Dict[str, str]]:
        if not text or not text.strip():
            return []

        # Remove page separators for continuous logical section chunking
        clean_text = re.sub(r'--- Page \d+ ---', '', text).strip()
        total_len = len(clean_text)

        # 1. Dynamically compute chunk size budgets on-the-go based on total character count
        if total_len < 30_000:       # Small contracts (< ~10 pages)
            target_chunk_chars = 4_000
            max_chunk_chars = 8_000
            min_chunk_chars = 150
        elif total_len < 80_000:     # Medium contracts (~10-25 pages)
            target_chunk_chars = 8_000
            max_chunk_chars = 14_000
            min_chunk_chars = 300
        elif total_len < 160_000:    # Large contracts (~25-50 pages)
            target_chunk_chars = 12_000
            max_chunk_chars = 18_000
            min_chunk_chars = 500
        else:                        # Enterprise / Very large contracts (50-100+ pages)
            target_chunk_chars = 16_000
            max_chunk_chars = 24_000
            min_chunk_chars = 800

        # 2. Primary split on major section boundaries
        raw_chunks = cls.SECTION_PATTERN.split(clean_text)
        
        # Fallback to double newline paragraphs if no standard section markers exist
        if len(raw_chunks) <= 1:
            raw_chunks = clean_text.split('\n\n')

        # 3. Pass 1: Filter empty chunks & subdivide oversized blocks exceeding max_chunk_chars
        normalized: List[str] = []
        for chunk in raw_chunks:
            c_str = chunk.strip()
            if not c_str:
                continue
            if len(c_str) > max_chunk_chars:
                # Subdivide oversized block on clean paragraph boundaries
                paras = c_str.split('\n\n')
                current = ''
                for p in paras:
                    p_clean = p.strip()
                    if not p_clean:
                        continue
                    if len(current) + len(p_clean) > target_chunk_chars and len(current) >= min_chunk_chars:
                        normalized.append(current.strip())
                        current = p_clean
                    else:
                        current = (current + '\n\n' + p_clean).strip() if current else p_clean
                if current:
                    normalized.append(current.strip())
            else:
                normalized.append(c_str)

        # 4. Pass 2: Coalesce small adjacent chunks below min_chunk_chars
        coalesced: List[str] = []
        buffer = ''
        for c in normalized:
            if not buffer:
                buffer = c
            elif len(buffer) < min_chunk_chars or (len(buffer) + len(c) <= target_chunk_chars):
                buffer = buffer + '\n\n' + c
            else:
                coalesced.append(buffer)
                buffer = c
        if buffer:
            coalesced.append(buffer)

        # 5. Build final structured clause objects with extracted titles
        clauses: List[Dict[str, str]] = []
        for idx, c_text in enumerate(coalesced, 1):
            lines = [l.strip() for l in c_text.split('\n') if len(l.strip()) > 3]
            first_line = lines[0][:60] if lines else f"Clause {idx}"
            clauses.append({
                "clause_number": idx,
                "clause_name": first_line if len(first_line) > 5 else f"Clause {idx}",
                "text": c_text
            })

        return clauses
