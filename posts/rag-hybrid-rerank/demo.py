"""Hybrid retrieval demo. --smoke checks orchestration without model downloads."""
import argparse
import math
import re
from collections import Counter, defaultdict
from time import perf_counter

PARENTS = {
    'retry': '错误码 E1042 表示请求超过速率限制。客户端应当指数退避，并尊重 Retry-After。不要立即无限重试。',
    'timeout': '请求超时不代表服务端没有完成操作。写请求应使用幂等键，超时后先查询处理结果。',
    'backup': '数据库备份需要定期执行恢复演练。单纯备份成功不代表恢复链路可用。',
    'cache': '缓存需要容量限制。无界缓存会持续持有对象，使垃圾回收无法释放这些内存。',
}


def tokenize(text):
    return re.findall(r'[a-z0-9_-]+|[\u4e00-\u9fff]', text.lower())


def make_children(parents, size=36, overlap=8):
    assert 0 <= overlap < size
    children = []
    for pid, text in parents.items():
        for start in range(0, len(text), size - overlap):
            children.append({'id': f'{pid}:{start}', 'parent_id': pid,
                             'start': start, 'text': text[start:start + size]})
            if start + size >= len(text):
                break
    return children


def bm25(query, texts, k1=1.5, b=0.75):
    docs = [Counter(tokenize(t)) for t in texts]
    lengths = [sum(d.values()) for d in docs]
    avg = sum(lengths) / max(len(lengths), 1)
    scores = [0.0] * len(docs)
    for term in set(tokenize(query)):
        df = sum(term in doc for doc in docs)
        idf = math.log(1 + (len(docs) - df + 0.5) / (df + 0.5))
        for i, doc in enumerate(docs):
            tf = doc[term]
            denominator = tf + k1 * (1 - b + b * lengths[i] / (avg or 1))
            scores[i] += idf * tf * (k1 + 1) / denominator
    return scores


def ranked(scores, limit):
    return sorted(range(len(scores)), key=lambda i: (-float(scores[i]), i))[:limit]


def rrf(rankings, k=60):
    scores = defaultdict(float)
    for ranking in rankings:
        for rank, index in enumerate(ranking, 1):
            scores[index] += 1 / (k + rank)
    return sorted(scores, key=lambda i: (-scores[i], i))


def pack_parents(ordered, children, parents, char_budget=180):
    selected, seen, used = [], set(), 0
    for index in ordered:
        pid = children[index]['parent_id']
        if pid in seen:
            continue
        seen.add(pid)
        text = parents[pid]
        if used + len(text) > char_budget:
            continue
        selected.append({'parent_id': pid, 'text': text,
                         'evidence_child': children[index]['id']})
        used += len(text)
    return selected


def retrieve(query, children, parents, embedder, reranker, vectors):
    timings = {}
    start = perf_counter()
    q = embedder.encode([query], normalize_embeddings=True)
    dense = ranked(vectors @ q[0], 6)
    timings['dense_ms'] = (perf_counter() - start) * 1000
    start = perf_counter()
    sparse = ranked(bm25(query, [c['text'] for c in children]), 6)
    candidates = rrf([dense, sparse])[:6]
    timings['sparse_fuse_ms'] = (perf_counter() - start) * 1000
    start = perf_counter()
    scores = reranker.predict([(query, children[i]['text']) for i in candidates])
    ordered = [candidates[j] for j in ranked(scores, len(candidates))]
    timings['rerank_ms'] = (perf_counter() - start) * 1000
    packed = pack_parents(ordered, children, parents)
    return packed, timings


def smoke():
    children = make_children(PARENTS)
    scores = bm25('E1042', [c['text'] for c in children])
    assert children[ranked(scores, 1)[0]]['parent_id'] == 'retry'
    assert rrf([[0, 1], [1, 2]])[0] == 1
    assert rrf([]) == []
    same_parent = [i for i, c in enumerate(children) if c['parent_id'] == 'retry']
    assert len(pack_parents(same_parent, children, PARENTS)) == 1
    assert pack_parents(same_parent, children, PARENTS, char_budget=1) == []
    # Test pipeline wiring with deterministic doubles, not semantic model quality.
    class Matrix:
        def __matmul__(self, query):
            return bm25(query, [c['text'] for c in children])
    class Embedder:
        def encode(self, texts, **kwargs):
            return texts
    class Reranker:
        def predict(self, pairs):
            return [float('E1042' in text) for _, text in pairs]
    packed, timings = retrieve('E1042', children, PARENTS, Embedder(), Reranker(), Matrix())
    assert packed[0]['parent_id'] == 'retry'
    assert set(timings) == {'dense_ms', 'sparse_fuse_ms', 'rerank_ms'}
    print('PASS: BM25, RRF, parent dedup, budget, pipeline wiring (no models)')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--smoke', action='store_true')
    parser.add_argument('--query', default='错误码 E1042 应该如何处理？')
    args = parser.parse_args()
    if args.smoke:
        smoke()
        return
    from sentence_transformers import CrossEncoder, SentenceTransformer
    children = make_children(PARENTS)
    embedder = SentenceTransformer('intfloat/multilingual-e5-small', device='cpu')
    reranker = CrossEncoder('BAAI/bge-reranker-v2-m3', device='cpu', max_length=512)
    # E5 requires query:/passage: prefixes, also for non-English input.
    class E5Query:
        def encode(self, texts, **kwargs):
            return embedder.encode(['query: ' + t for t in texts], **kwargs)
    vectors = embedder.encode(['passage: ' + c['text'] for c in children],
                              normalize_embeddings=True)
    packed, timings = retrieve(args.query, children, PARENTS, E5Query(), reranker, vectors)
    print(timings)
    for item in packed:
        print(item)


if __name__ == '__main__':
    main()
