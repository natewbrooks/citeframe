"""Add scoped originals and typed evidence fragments."""

import pgvector.sqlalchemy
import sqlalchemy as sa
from alembic import op

revision = "0002_documents_fragments"
down_revision = "0001_identity_workspaces"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_kind", sa.Text(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("media_type", sa.Text(), nullable=False),
        sa.Column("document_kind", sa.Text(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("object_state", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("index_status", sa.Text(), nullable=False),
        sa.Column("embedding_profile", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consented_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consent_version", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "(document_kind IN ('pdf','word','spreadsheet','text') AND index_status<>'not_applicable') OR (document_kind NOT IN ('pdf','word','spreadsheet','text') AND index_status='not_applicable')",
            name="ck_documents_index_kind",
        ),
        sa.CheckConstraint(
            "(index_status='indexed') = (embedding_profile IS NOT NULL)",
            name="ck_documents_index_profile",
        ),
        sa.CheckConstraint(
            "(workspace_kind='curated' AND expires_at IS NULL AND consented_at IS NULL AND consent_version IS NULL AND status<>'deleting') OR (workspace_kind='personal' AND document_kind IN ('pdf','word','spreadsheet','text') AND (expires_at IS NULL OR expires_at > created_at) AND consented_at IS NOT NULL AND consent_version IS NOT NULL AND length(consent_version) BETWEEN 1 AND 80)",
            name="ck_documents_workspace_policy",
        ),
        sa.CheckConstraint(
            "document_kind IN ('pdf','word','spreadsheet','text','inventory_xlsx','network_xml','findings_json','policy_yaml')",
            name="ck_documents_kind",
        ),
        sa.CheckConstraint(
            "index_status IN ('not_applicable','pending','indexing','indexed','failed')",
            name="ck_documents_index_status",
        ),
        sa.CheckConstraint(
            "index_status NOT IN ('indexing','indexed','failed') OR status='ready'",
            name="ck_documents_index_ready",
        ),
        sa.CheckConstraint(
            "object_state IN ('uncertain','stored','missing')",
            name="ck_documents_object_state",
        ),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="ck_documents_sha256"),
        sa.CheckConstraint(
            "status IN ('reserved','processing','ready','failed','deleting')",
            name="ck_documents_status",
        ),
        sa.CheckConstraint(
            "status NOT IN ('processing','ready') OR object_state='stored'",
            name="ck_documents_stored",
        ),
        sa.CheckConstraint(
            "status<>'reserved' OR object_state='uncertain'",
            name="ck_documents_reserved",
        ),
        sa.CheckConstraint(
            "storage_key LIKE workspace_kind || '/%'",
            name="ck_documents_storage_prefix",
        ),
        sa.CheckConstraint(
            "length(embedding_profile) BETWEEN 1 AND 200",
            name="ck_documents_embedding_profile",
        ),
        sa.CheckConstraint("length(error_code) <= 80", name="ck_documents_error_code"),
        sa.CheckConstraint(
            "length(error_detail) <= 500", name="ck_documents_error_detail"
        ),
        sa.CheckConstraint(
            "length(filename) BETWEEN 1 AND 255", name="ck_documents_filename"
        ),
        sa.CheckConstraint(
            "length(media_type) BETWEEN 1 AND 120", name="ck_documents_media_type"
        ),
        sa.CheckConstraint(
            "length(storage_key) BETWEEN 1 AND 512", name="ck_documents_storage_key"
        ),
        sa.CheckConstraint("size_bytes > 0", name="ck_documents_size"),
        sa.CheckConstraint("updated_at >= created_at", name="ck_documents_timestamps"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "workspace_kind"],
            ["workspaces.id", "workspaces.kind"],
            name="fk_documents_workspace",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_documents")),
        sa.UniqueConstraint("storage_key", name="uq_documents_storage_key"),
        sa.UniqueConstraint(
            "workspace_id", "id", "document_kind", name="uq_documents_workspace_id_kind"
        ),
        sa.UniqueConstraint(
            "workspace_id", "sha256", name="uq_documents_workspace_hash"
        ),
    )
    op.create_index(
        "documents_expiry",
        "documents",
        ["expires_at"],
        unique=False,
        postgresql_where=sa.text("expires_at IS NOT NULL"),
    )
    op.create_index(
        "documents_recovery",
        "documents",
        ["status", "index_status", "updated_at"],
        unique=False,
    )
    op.create_index(
        "documents_workspace_created",
        "documents",
        ["workspace_id", "created_at", "id"],
        unique=False,
    )
    op.create_table(
        "source_fragments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("document_kind", sa.Text(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("locator", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("text_sha256", sa.Text(), nullable=False),
        sa.Column("embedding", pgvector.sqlalchemy.VECTOR(768), nullable=True),
        sa.CheckConstraint(
            "(document_kind='pdf' AND kind='pdf_text') OR (document_kind='word' AND kind='word_text') OR (document_kind='spreadsheet' AND kind='sheet_rows') OR (document_kind='text' AND kind='text_block') OR (document_kind='inventory_xlsx' AND kind='inventory_row') OR (document_kind='network_xml' AND kind='network_row') OR (document_kind='findings_json' AND kind='finding_row') OR (document_kind='policy_yaml' AND kind='policy_rule')",
            name="ck_fragments_kind",
        ),
        sa.CheckConstraint(
            "embedding IS NULL OR kind IN ('pdf_text','word_text','sheet_rows','text_block')",
            name="ck_fragments_embedding_kind",
        ),
        sa.CheckConstraint(
            "text_sha256 ~ '^[0-9a-f]{64}$'", name="ck_fragments_sha256"
        ),
        sa.CheckConstraint(
            "length(content) BETWEEN 1 AND 16000", name="ck_fragments_content"
        ),
        sa.CheckConstraint(
            "length(locator) BETWEEN 1 AND 250", name="ck_fragments_locator"
        ),
        sa.CheckConstraint("ordinal >= 1", name="ck_fragments_ordinal"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "document_id", "document_kind"],
            ["documents.workspace_id", "documents.id", "documents.document_kind"],
            name="fk_fragments_document",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_fragments")),
        sa.UniqueConstraint(
            "document_id", "locator", name="uq_fragments_document_locator"
        ),
        sa.UniqueConstraint(
            "document_id", "ordinal", name="uq_fragments_document_ordinal"
        ),
        sa.UniqueConstraint(
            "workspace_id", "id", "kind", name="uq_fragments_workspace_id_kind"
        ),
        sa.UniqueConstraint("workspace_id", "id", name="uq_fragments_workspace_id"),
    )

    op.execute("""CREATE FUNCTION set_document_updated_at() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
        NEW.updated_at := GREATEST(now(), OLD.updated_at);
        RETURN NEW;
        END $$""")
    op.execute("""CREATE TRIGGER documents_updated_at BEFORE UPDATE ON documents
        FOR EACH ROW EXECUTE FUNCTION set_document_updated_at()""")


def downgrade():
    op.drop_table("source_fragments")
    op.drop_table("documents")
    op.execute("DROP FUNCTION set_document_updated_at()")
