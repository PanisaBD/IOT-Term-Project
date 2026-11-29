"""
Adds residents' faces to the AWS Rekognition face collection (run once,
and again whenever you add photos).

Folder layout (one sub-folder per person, 1-3 clear photos each):

    C:\\IOT-Server\\faces\\
        Yogurt\\  1.jpg  2.jpg
        Friend\\  1.jpg

Usage (PowerShell, from C:\\IOT-Server\\web_backend):
    .\\register_face.ps1                 add every photo in ..\\faces
    .\\register_face.ps1 --list          show the faces in the collection
    .\\register_face.ps1 --reset         delete the collection and start again

Uses S3_REGION / S3_ACCESS_KEY_ID / S3_SECRET_ACCESS_KEY from .env and
REKOGNITION_COLLECTION (default "iot-residents").
"""

import argparse
import os
import re
import sys
from pathlib import Path

import boto3

DEFAULT_FACES_DIR = Path(__file__).resolve().parents[1] / "faces"
IMAGE_TYPES = {".jpg", ".jpeg", ".png"}
MAX_BYTES = 5 * 1024 * 1024   # Rekognition limit for images sent directly


def client():
    return boto3.client(
        "rekognition",
        region_name=os.environ.get("S3_REGION") or "us-east-1",
        aws_access_key_id=os.environ.get("S3_ACCESS_KEY_ID"),
        aws_secret_access_key=os.environ.get("S3_SECRET_ACCESS_KEY"),
    )


def safe_name(name: str) -> str:
    """ExternalImageId only allows letters, digits and _ . - :"""
    return re.sub(r"[^A-Za-z0-9_.\-:]", "_", name.strip()) or "person"


def ensure_collection(rek, collection_id: str) -> None:
    try:
        rek.describe_collection(CollectionId=collection_id)
    except rek.exceptions.ResourceNotFoundException:
        rek.create_collection(CollectionId=collection_id)
        print(f"Created face collection '{collection_id}'")


def list_faces(rek, collection_id: str) -> None:
    try:
        faces, token = [], None
        while True:
            kwargs = {"CollectionId": collection_id, "MaxResults": 100}
            if token:
                kwargs["NextToken"] = token
            res = rek.list_faces(**kwargs)
            faces += res["Faces"]
            token = res.get("NextToken")
            if not token:
                break
    except rek.exceptions.ResourceNotFoundException:
        print(f"Collection '{collection_id}' does not exist yet.")
        return

    print(f"{len(faces)} face(s) in '{collection_id}':")
    counts: dict[str, int] = {}
    for f in faces:
        counts[f.get("ExternalImageId", "?")] = counts.get(f.get("ExternalImageId", "?"), 0) + 1
    for name, n in sorted(counts.items()):
        print(f"  {name}: {n} photo(s)")


def register(rek, collection_id: str, faces_dir: Path) -> None:
    if not faces_dir.is_dir():
        sys.exit(f"Folder not found: {faces_dir}\nCreate it with one sub-folder per person.")

    ensure_collection(rek, collection_id)

    # Skip photos already added (re-running the script does not duplicate faces)
    existing = set()
    token = None
    while True:
        kwargs = {"CollectionId": collection_id, "MaxResults": 100}
        if token:
            kwargs["NextToken"] = token
        res = rek.list_faces(**kwargs)
        existing |= {(f.get("ExternalImageId"), f.get("ImageId")) for f in res["Faces"]}
        token = res.get("NextToken")
        if not token:
            break
    added_names = {name for name, _ in existing}

    total = 0
    for person_dir in sorted(p for p in faces_dir.iterdir() if p.is_dir()):
        name = safe_name(person_dir.name)
        photos = sorted(p for p in person_dir.iterdir() if p.suffix.lower() in IMAGE_TYPES)
        if not photos:
            print(f"{name}: no photos, skipped")
            continue
        if name in added_names:
            print(f"{name}: already registered (use --reset to re-add)")
            continue

        for photo in photos:
            data = photo.read_bytes()
            if len(data) > MAX_BYTES:
                print(f"  {photo.name}: larger than 5 MB, resize it first - skipped")
                continue
            res = rek.index_faces(
                CollectionId=collection_id,
                Image={"Bytes": data},
                ExternalImageId=name,
                MaxFaces=1,                 # the largest face in the photo
                QualityFilter="AUTO",
                DetectionAttributes=[],
            )
            if res["FaceRecords"]:
                total += 1
                print(f"  {name} <- {photo.name}: added")
            else:
                reasons = [r for u in res.get("UnindexedFaces", []) for r in u.get("Reasons", [])]
                print(f"  {name} <- {photo.name}: no usable face {reasons or ''} - use a clearer photo")

    print(f"\nDone: {total} face(s) added to '{collection_id}'.")
    list_faces(rek, collection_id)


def main() -> None:
    parser = argparse.ArgumentParser(description="Register residents' faces in AWS Rekognition")
    parser.add_argument("--faces", type=Path, default=DEFAULT_FACES_DIR, help="folder of person sub-folders")
    parser.add_argument("--list", action="store_true", help="list faces in the collection")
    parser.add_argument("--reset", action="store_true", help="delete the collection first")
    args = parser.parse_args()

    collection_id = os.environ.get("REKOGNITION_COLLECTION", "iot-residents")
    rek = client()

    if args.list:
        list_faces(rek, collection_id)
        return

    if args.reset:
        try:
            rek.delete_collection(CollectionId=collection_id)
            print(f"Deleted collection '{collection_id}'")
        except rek.exceptions.ResourceNotFoundException:
            pass

    register(rek, collection_id, args.faces)


if __name__ == "__main__":
    main()
