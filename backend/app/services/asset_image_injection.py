"""Copy adopted visual assets into their associated storyboard shots."""
from pathlib import Path

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.db.models import AssetImage, Character, Prop, Scene, Shot, ShotCharacter, ShotProp, ShotReferenceImage
from app.services.shot_refs import MAX_REF_BYTES, MAX_REFS_PER_SHOT, add_shot_ref


def inject_image_into_shot(db: Session, image: AssetImage, shot: Shot, name: str, data: bytes | None = None) -> str:
    refs = list(db.scalars(select(ShotReferenceImage).where(ShotReferenceImage.shot_id == shot.id)))
    if any(f"asset_image_id={image.id}" in (ref.note or "") for ref in refs):
        return "already_present"
    if len(refs) >= MAX_REFS_PER_SHOT:
        return "skipped_limit"
    if data is None:
        data = Path(image.stored_path).read_bytes()
    add_shot_ref(db, shot, data, image.original_name, "reference", f"视觉资产图：{name} · asset_image_id={image.id}")
    return "injected_shots"


def sync_adopted_images_to_shot(db: Session, shot: Shot) -> None:
    """Also adopt existing images when a new shot is linked to an asset."""
    chars = list(db.scalars(select(ShotCharacter.character_id).where(ShotCharacter.shot_id == shot.id)))
    props = list(db.scalars(select(ShotProp.prop_id).where(ShotProp.shot_id == shot.id)))
    links = []
    if chars:
        links.append(and_(AssetImage.asset_type == "character", AssetImage.asset_id.in_(chars)))
    if props:
        links.append(and_(AssetImage.asset_type == "prop", AssetImage.asset_id.in_(props)))
    if shot.scene_id:
        links.append(and_(AssetImage.asset_type == "scene", AssetImage.asset_id == shot.scene_id))
    if not links:
        return
    images = db.scalars(select(AssetImage).where(
        AssetImage.project_id == shot.project_id, AssetImage.is_confirmed == 1, or_(*links),
    ).order_by(AssetImage.created_at, AssetImage.id)).all()
    models = {"character": Character, "scene": Scene, "prop": Prop}
    for image in images:
        path = Path(image.stored_path)
        asset = db.get(models[image.asset_type], image.asset_id)
        if asset and path.is_file() and 0 < path.stat().st_size <= MAX_REF_BYTES:
            inject_image_into_shot(db, image, shot, asset.name)
