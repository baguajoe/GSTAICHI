"""Vincent's Channel: rename from Vincent's Corner, new categories, banner settings, free previews for visitors,
resume position, one view per member, and where members came from (?ref=)

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-12-03 12:00:00.000000

"""
import json
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c9d0e1f2a3b4'
down_revision = 'b8c9d0e1f2a3'
branch_labels = None
depends_on = None

# Values frozen here on purpose
SECTION_KEY = "vincents-corner"
OLD_NAME = "Vincent's Corner"
NEW_NAME = "Vincent's Channel"
CATEGORIES = ["Prague Workshop", "Explanation", "Demonstration", "Tip", "Correction", "Q&A", "Other"]
DESCRIPTION = "Workshops, explanations, demonstrations and tips from Vincent Chu."


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


def upgrade():
    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.add_column(sa.Column('signup_source', sa.String(length=40), nullable=True))
        batch_op.create_index(batch_op.f('ix_user_signup_source'), ['signup_source'], unique=False)

    with op.batch_alter_table('site_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('channel_banner_url', sa.String(length=500), nullable=True))
        batch_op.add_column(sa.Column('channel_description', sa.String(length=300), nullable=True))

    with op.batch_alter_table('playback_session', schema=None) as batch_op:
        batch_op.alter_column('user_id', existing_type=sa.Integer(), nullable=True)

    op.create_table(
        'video_progress',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('video_id', sa.Integer(), nullable=False),
        sa.Column('position_seconds', sa.Integer(), server_default='0', nullable=False),
        sa.Column('duration_seconds', sa.Integer(), nullable=True),
        sa.Column('watched', sa.Text(), nullable=True),
        sa.Column('percent_watched', sa.Integer(), server_default='0', nullable=False),
        sa.Column('completed_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['user.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['video_id'], ['video.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'video_id', name='uq_video_progress_user_video'),
    )
    with op.batch_alter_table('video_progress', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_video_progress_user_id'), ['user_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_video_progress_updated_at'), ['updated_at'], unique=False)

    op.create_table(
        'video_view',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('video_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['user.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['video_id'], ['video.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'video_id', name='uq_video_view_user_video'),
    )
    with op.batch_alter_table('video_view', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_video_view_video_id'), ['video_id'], unique=False)

    conn = op.get_bind()
    # Old view counts were never counted; start every video at 0
    conn.execute(sa.text("UPDATE video SET views = 0 WHERE views IS NULL"))

    # The rename. Existing videos keep their section key and their category.
    rows = conn.execute(sa.text("SELECT id, video_sections, corner_name, corner_categories FROM site_settings")).fetchall()
    for row_id, sections, name, categories in rows:
        sections = _json(sections) or []
        for s in sections:
            if s.get("key") == SECTION_KEY and s.get("label") in (OLD_NAME, None, ""):
                s["label"] = NEW_NAME
        old = _json(categories) or []
        merged = CATEGORIES + [c for c in old if c not in CATEGORIES]
        conn.execute(
            sa.text("UPDATE site_settings SET video_sections = :sections, corner_name = :name, "
                    "corner_categories = :cats, channel_description = :description WHERE id = :id"),
            {"sections": json.dumps(sections), "name": NEW_NAME if name in (OLD_NAME, "", None) else name,
             "cats": json.dumps(merged), "description": DESCRIPTION, "id": row_id},
        )


def downgrade():
    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, video_sections, corner_name FROM site_settings")).fetchall()
    for row_id, sections, name in rows:
        sections = _json(sections) or []
        for s in sections:
            if s.get("key") == SECTION_KEY and s.get("label") == NEW_NAME:
                s["label"] = OLD_NAME
        conn.execute(sa.text("UPDATE site_settings SET video_sections = :sections, corner_name = :name WHERE id = :id"),
                     {"sections": json.dumps(sections), "name": OLD_NAME if name == NEW_NAME else name, "id": row_id})

    with op.batch_alter_table('video_view', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_video_view_video_id'))
    op.drop_table('video_view')

    with op.batch_alter_table('video_progress', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_video_progress_updated_at'))
        batch_op.drop_index(batch_op.f('ix_video_progress_user_id'))
    op.drop_table('video_progress')

    # Visitor sessions have no member; they must go before the column can be required again
    conn.execute(sa.text("DELETE FROM playback_session WHERE user_id IS NULL"))
    with op.batch_alter_table('playback_session', schema=None) as batch_op:
        batch_op.alter_column('user_id', existing_type=sa.Integer(), nullable=False)

    with op.batch_alter_table('site_settings', schema=None) as batch_op:
        batch_op.drop_column('channel_description')
        batch_op.drop_column('channel_banner_url')

    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_user_signup_source'))
        batch_op.drop_column('signup_source')
