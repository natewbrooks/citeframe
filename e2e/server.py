"""End-to-end app: the release app with deterministic provider fakes and a fixed region."""

import json
import re

import app.region
from app.constants import VECTOR_DIMENSIONS
from app.generation import GenerationError
from app.main import create_app
from app.settings import load_settings

app.region.country_of = lambda address: "US"


class Embedder:
    """Every text gets the same vector, so retrieval returns every passage."""

    profile = "fake/e2e/768"

    def vector(self):
        return [1.0] + [0.0] * (VECTOR_DIMENSIONS - 1)

    def embed_documents(self, texts):
        return [self.vector() for _ in texts]

    def embed_query(self, text):
        return self.vector()


class Generator:
    """Cites up to three supplied sources. A prompt containing OUTAGE fails."""

    def generate(self, system, prompt):
        if "OUTAGE" in prompt:
            raise GenerationError("unavailable")
        ids = list(dict.fromkeys(re.findall(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", prompt)))
        return json.dumps({"text": "Fake answer from the supplied files.", "source_ids": ids[:3]})


application = create_app(load_settings())
application.state.embedder = Embedder()
application.state.generator = Generator()
app = application
