from __future__ import annotations

import unittest

from agent_platform.knowledge.embedding import EmbeddingProfile, VersionedEmbedder

DIMENSIONS = 1024


def vector(*head: float) -> list[float]:
    """1024 维向量：前几位给值，其余补 0（EmbeddingProfile 只接受 1024/1536 维）。"""
    return [*head, *([0.0] * (DIMENSIONS - len(head)))]


class Provider:
    async def embed_query(self, text):
        return vector(3.0, 4.0)

    async def embed_documents(self, texts):
        return [vector(3.0, 4.0) for _ in texts]


class BrokenProvider(Provider):
    async def embed_query(self, text):
        return [1.0]


class EmbeddingAdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_version_key_and_normalization(self):
        embedder = VersionedEmbedder(
            Provider(), EmbeddingProfile("demo", "2026-01", dimensions=DIMENSIONS, normalize=True)
        )
        self.assertEqual(embedder.storage_key, "demo@2026-01")
        query = await embedder.embed_query("hello")
        self.assertEqual(len(query), DIMENSIONS)
        self.assertEqual(query[:2], [0.6, 0.8])
        documents = await embedder.embed_documents(["hello"])
        self.assertEqual(documents[0][:2], [0.6, 0.8])

    async def test_rejects_dimension_mismatch(self):
        embedder = VersionedEmbedder(BrokenProvider(), EmbeddingProfile("demo", "v1", DIMENSIONS))
        with self.assertRaisesRegex(ValueError, "dimension mismatch"):
            await embedder.embed_query("hello")

    async def test_rejects_empty_input_and_non_finite_values(self):
        embedder = VersionedEmbedder(Provider(), EmbeddingProfile("demo", "v1", DIMENSIONS))
        with self.assertRaises(ValueError):
            await embedder.embed_query(" ")
        class NonFinite(Provider):
            async def embed_query(self, text):
                return vector(float("nan"), 0.0)
        with self.assertRaisesRegex(ValueError, "finite"):
            await VersionedEmbedder(NonFinite(), EmbeddingProfile("demo", "v1", DIMENSIONS)).embed_query("x")


if __name__ == "__main__":
    unittest.main()
