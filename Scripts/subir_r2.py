import hashlib
import json
import mimetypes
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

import boto3
from botocore.config import Config

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "r2_config.json")
ALLOWED_EXTS = {".mp3", ".json", ".png", ".jpg", ".jpeg", ".webp"}


def print_out(msg):
    print(msg)
    sys.stdout.flush()


def load_r2_config():
    cfg = {
        "bucket_name": "",
        "endpoint_url": "",
        "access_key_id": "",
        "secret_access_key": "",
        "public_base_url": "",
    }
    if os.path.isfile(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    cfg.update({k: str(v).strip() for k, v in data.items() if v is not None})
        except Exception as e:
            print_out(f"[AVISO] No se pudo leer r2_config.json: {e}")

    # Permitir sobreescritura por variables de entorno
    cfg["bucket_name"] = os.environ.get("R2_BUCKET_NAME", cfg["bucket_name"]).strip()
    cfg["endpoint_url"] = os.environ.get("R2_ENDPOINT", cfg["endpoint_url"]).strip()
    cfg["access_key_id"] = os.environ.get("R2_ACCESS_KEY_ID", cfg["access_key_id"]).strip()
    cfg["secret_access_key"] = os.environ.get("R2_SECRET_ACCESS_KEY", cfg["secret_access_key"]).strip()
    cfg["public_base_url"] = os.environ.get("R2_PUBLIC_URL", cfg["public_base_url"]).strip().rstrip("/")
    return cfg


def is_r2_configured():
    cfg = load_r2_config()
    return bool(cfg["bucket_name"] and cfg["endpoint_url"] and cfg["access_key_id"] and cfg["secret_access_key"])


def get_s3_client():
    cfg = load_r2_config()
    if not (cfg["endpoint_url"] and cfg["access_key_id"] and cfg["secret_access_key"]):
        raise RuntimeError(
            "Faltan credenciales de Cloudflare R2 en Scripts/r2_config.json "
            "(access_key_id, secret_access_key, endpoint_url)."
        )
    client = boto3.client(
        "s3",
        endpoint_url=cfg["endpoint_url"],
        aws_access_key_id=cfg["access_key_id"],
        aws_secret_access_key=cfg["secret_access_key"],
        region_name="auto",
        config=Config(max_pool_connections=20),
    )
    return client, cfg["bucket_name"]


def get_content_type(path: str) -> str:
    lower = path.lower()
    if lower.endswith(".mp3"):
        return "audio/mpeg"
    if lower.endswith(".json"):
        return "application/json; charset=utf-8"
    if lower.endswith(".png"):
        return "image/png"
    if lower.endswith(".jpg") or lower.endswith(".jpeg"):
        return "image/jpeg"
    if lower.endswith(".webp"):
        return "image/webp"
    guessed, _ = mimetypes.guess_type(path)
    return guessed or "application/octet-stream"


def file_md5(path: str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def list_bucket_objects(prefix: str = ""):
    """Retorna dict {rel_key: {'size': int, 'etag': str}} del bucket R2."""
    s3, bucket = get_s3_client()
    result = {}
    paginator = s3.get_paginator("list_objects_v2")
    kwargs = {"Bucket": bucket}
    if prefix:
        kwargs["Prefix"] = prefix.strip("/") + "/"
    for page in paginator.paginate(**kwargs):
        for obj in page.get("Contents", []):
            result[obj["Key"]] = {
                "size": obj["Size"],
                "etag": (obj.get("ETag") or "").strip('"'),
            }
    return result


def upload_single_file(local_path: str, rel_key: str):
    if not is_r2_configured():
        return False
    s3, bucket = get_s3_client()
    rel_key = rel_key.replace("\\", "/").lstrip("/")
    s3.upload_file(
        local_path,
        bucket,
        rel_key,
        ExtraArgs={"ContentType": get_content_type(local_path)},
    )
    return True


def delete_single_key(rel_key: str):
    if not is_r2_configured():
        return False
    s3, bucket = get_s3_client()
    rel_key = rel_key.replace("\\", "/").lstrip("/")
    s3.delete_object(Bucket=bucket, Key=rel_key)
    return True


def discover_flavor_folders():
    folders = []
    for item in sorted(os.listdir(BASE_DIR)):
        item_path = os.path.join(BASE_DIR, item)
        if os.path.isdir(item_path) and os.path.isdir(os.path.join(item_path, "audios")):
            folders.append(item)
    return folders


def sync_r2(target_folder=None):
    print_out("=================================================")
    print_out(" SINCRONIZANDO CATALOGO CON CLOUDFLARE R2")
    print_out("=================================================")

    if not is_r2_configured():
        print_out("[ERROR] Configura tus claves R2 en: Scripts/r2_config.json")
        return False

    folders = discover_flavor_folders()
    if target_folder and target_folder not in ("*", "todas"):
        if target_folder in folders:
            folders = [target_folder]
        else:
            print_out(f"[ERROR] La carpeta '{target_folder}' no existe o no tiene audios.")
            return False

    if not folders:
        print_out("[AVISO] No se encontraron carpetas con audios para sincronizar.")
        return True

    s3, bucket = get_s3_client()
    prefix = folders[0] if len(folders) == 1 else ""
    print_out(f"[INFO] Consultando archivos actuales en R2 (bucket: {bucket})...")
    existing = list_bucket_objects(prefix=prefix)
    print_out(f"[INFO] Objetos encontrados en R2: {len(existing)}")

    to_upload = []
    skipped = 0

    for folder in folders:
        fdir = os.path.join(BASE_DIR, folder)
        for root, _, files in os.walk(fdir):
            for fname in files:
                ext = os.path.splitext(fname)[1].lower()
                if ext not in ALLOWED_EXTS:
                    continue
                full_path = os.path.join(root, fname)
                rel_key = os.path.relpath(full_path, BASE_DIR).replace("\\", "/")
                local_size = os.path.getsize(full_path)
                remote = existing.get(rel_key)

                if remote is not None:
                    # Para ringtones.json comparamos MD5 exacto; para media basta tamaño (si no es multipart)
                    if fname == "ringtones.json":
                        if remote["size"] == local_size and remote["etag"] == file_md5(full_path):
                            skipped += 1
                            continue
                    elif remote["size"] == local_size:
                        skipped += 1
                        continue

                to_upload.append((full_path, rel_key))

    print_out(f"[INFO] Sin cambios (omitidos): {skipped} | Nuevos/Modificados por subir: {len(to_upload)}")

    if not to_upload:
        print_out("\n[OK] Cloudflare R2 ya esta 100% al dia.")
        return True

    def _upload(item):
        full_path, rel_key = item
        s3.upload_file(
            full_path,
            bucket,
            rel_key,
            ExtraArgs={"ContentType": get_content_type(full_path)},
        )
        return rel_key

    done = 0
    errors = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = [pool.submit(_upload, item) for item in to_upload]
        for fut in as_completed(futures):
            done += 1
            try:
                key = fut.result()
                if len(to_upload) <= 30 or done % 25 == 0 or done == len(to_upload):
                    print_out(f"  [OK {done}/{len(to_upload)}] {key}")
            except Exception as e:
                errors.append(str(e))
                print_out(f"  [ERROR] {e}")

    print_out("\n=================================================")
    print_out(f" RESUMEN R2: Subidos={len(to_upload) - len(errors)} | Omitidos={skipped} | Errores={len(errors)}")
    print_out("=================================================")
    return len(errors) == 0


def interactive_menu():
    folders = discover_flavor_folders()
    if not folders:
        print_out("[!] No se encontraron carpetas de generos con audios.")
        return False

    print_out("=================================================")
    print_out("   SUBIR CATALOGO A CLOUDFLARE R2")
    print_out("=================================================")
    print_out(f" 0) Subir TODAS las carpetas ({len(folders)})")
    for i, f in enumerate(folders, 1):
        print_out(f" {i:2d}) {f}")
    print_out("")
    choice = input("Elige 0 para TODAS, o numeros separados por coma (ej: 1, 3): ").strip()
    if not choice:
        print_out("Cancelado.")
        return True
    if choice == "0":
        return sync_r2(None)

    selected = []
    for part in choice.split(","):
        part = part.strip()
        if part.isdigit():
            idx = int(part)
            if 1 <= idx <= len(folders):
                selected.append(folders[idx - 1])
            else:
                print_out(f"[AVISO] Numero fuera de rango: {part}")
        elif part in folders:
            selected.append(part)
        else:
            print_out(f"[AVISO] Opcion no reconocida: {part}")

    if not selected:
        print_out("[ERROR] No seleccionaste ninguna carpeta valida.")
        return False

    all_ok = True
    for f in dict.fromkeys(selected):
        if not sync_r2(f):
            all_ok = False
    return all_ok


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1].strip() == "--menu":
        ok = interactive_menu()
    else:
        arg = sys.argv[1].strip() if len(sys.argv) > 1 else None
        ok = sync_r2(arg)
    sys.exit(0 if ok else 1)
