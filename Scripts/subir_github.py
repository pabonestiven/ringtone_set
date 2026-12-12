import os
import re
import subprocess
import sys
import time

def print_out(msg):
    print(msg)
    sys.stdout.flush()

def run_command(cmd, cwd=None, hide_output=False):
    """Ejecuta un comando y retorna su output y codigo de salida"""
    try:
        if sys.platform == "win32":
            # Usar shell en Windows para que reconozca los binarios globales
            result = subprocess.run(cmd, cwd=cwd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
        else:
            result = subprocess.run(cmd, cwd=cwd, shell=False, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
            
        if not hide_output and result.stdout:
            print_out(result.stdout)
            
        return result.returncode, result.stdout
    except Exception as e:
        print_out(f"[ERROR EXCEPCION] {str(e)}")
        return 1, str(e)

def get_repo_info(base_dir):
    """Detecta dinámicamente el usuario/repositorio desde la configuración de Git"""
    repo_slug = "este repositorio"
    try:
        code, url = run_command("git config --get remote.origin.url", cwd=base_dir, hide_output=True)
        m = re.search(r"github\.com[:/]([^/]+)/([^/\.]+)", (url or "").strip())
        if m:
            repo_slug = f"{m.group(1)}/{m.group(2)}"
    except Exception:
        pass
    return repo_slug

def main():
    print_out("=================================================")
    print_out(" INICIANDO SUBIDA AUTOMATICA A GITHUB POR LOTES")
    print_out("=================================================")
    
    # 1. Configurar limites de git
    print_out("Configurando el limite de memoria de Git para archivos pesados...")
    run_command("git config --global http.postBuffer 524288000", hide_output=True)
    
    # 2. Verificacion global rapida
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    repo_slug = get_repo_info(base_dir)
    print_out(f"[INFO] Repositorio destino detectado: {repo_slug}")

    _, out_global = run_command("git status --porcelain", cwd=base_dir, hide_output=True)
    if not out_global or not out_global.strip():
        # Verificar si hay commits locales pendientes por subir
        code_ahead, out_ahead = run_command("git log @{u}..HEAD --oneline", cwd=base_dir, hide_output=True)
        if not out_ahead or not out_ahead.strip():
            print_out("\n[OK] El repositorio esta completamente al dia. No hay ningun cambio ni commit para subir.")
            print_out("\n=================================================")
            print_out(" PROCESO FINALIZADO SIN CAMBIOS")
            print_out("=================================================")
            sys.exit(0)
        else:
            print_out(f"\n[INFO] No hay archivos sin guardar, pero hay commits pendientes de subir a GitHub:\n{out_ahead.strip()}")
            print_out("  -> Enviando commits pendientes a GitHub (git push)...")
            push_code, push_out = run_command("git push", cwd=base_dir, hide_output=False)
            if push_code == 0:
                print_out("  [OK] Commits subidos con éxito.")
                try:
                    import subir_r2
                    print_out("\n>>> SINCRONIZANDO CON CLOUDFLARE R2 >>>\n")
                    subir_r2.sync_r2()
                except Exception as e:
                    print_out(f"[AVISO] No se pudo sincronizar con Cloudflare R2: {e}")
                sys.exit(0)
            else:
                if "403" in str(push_out) or "denied" in str(push_out):
                    print_out("\n[ERROR DE PERMISOS EN GITHUB]")
                    print_out(f"El usuario de Git actual no tiene permisos de escritura en {repo_slug}.")
                sys.exit(1)
    
    # 3. Descubrir carpetas que tienen un subdirectorio "audios"
    carpetas_validas = []
    
    for item in os.listdir(base_dir):
        item_path = os.path.join(base_dir, item)
        if os.path.isdir(item_path):
            if os.path.isdir(os.path.join(item_path, "audios")):
                carpetas_validas.append(item)
                
    if not carpetas_validas:
        print_out("No se encontraron carpetas con audios en el repositorio.")
    else:
        for folder in carpetas_validas:
            print_out(f"\n---> Evaluando carpeta: {folder}")
            
            # Agregamos todo en esta carpeta
            run_command(f'git add --all "{folder}/"', cwd=base_dir, hide_output=True)
            
            # Verificamos si realmente hay cambios nuevos en esta carpeta
            code, out = run_command(f'git status --porcelain "{folder}/"', cwd=base_dir, hide_output=True)
            
            if out and out.strip():
                print_out("  -> Cambios detectados. Guardando (commit)...")
                run_command(f'git commit -m "Agregando/actualizando audios y datos de {folder}"', cwd=base_dir, hide_output=True)
                
                max_retries = 3
                retry_count = 0
                push_success = False
                
                while retry_count < max_retries and not push_success:
                    print_out(f"  -> Subiendo a GitHub (push) [Intento {retry_count + 1}/{max_retries}]...")
                    push_code, push_out = run_command("git push", cwd=base_dir, hide_output=False)
                    
                    if push_code == 0:
                        push_success = True
                        print_out(f"  [OK] {folder} subido con exito.")
                    else:
                        retry_count += 1
                        print_out(f"  [ADVERTENCIA] Fallo la subida de {folder}. Reintentando...")
                        time.sleep(5)
                        
                if not push_success:
                    print_out(f"\n[ERROR CRITICO] No se pudo subir {folder} tras {max_retries} intentos.")
                    print_out("Para evitar fallos acumulativos, el script se detendra aqui.")
                    print_out("Los archivos ya estan guardados localmente.")
                    sys.exit(1)
            else:
                print_out(f"  [OK] No hay archivos nuevos o modificados en {folder}. Saltando.")

    print_out("\n---> Verificando si hay otros archivos sueltos (scripts, configuraciones)...")
    run_command("git add .", cwd=base_dir, hide_output=True)
    code_final, out_final = run_command("git status --porcelain", cwd=base_dir, hide_output=True)
    
    if out_final and out_final.strip():
        print_out("  -> Archivos extra detectados. Subiendo...")
        run_command('git commit -m "Actualizacion de archivos generales de configuracion"', cwd=base_dir, hide_output=True)
        run_command("git push", cwd=base_dir, hide_output=False)
        print_out("  [OK] Archivos generales subidos.")
    else:
        print_out("  [OK] Todo esta al dia.")
        
    print_out("\n=================================================")
    print_out(" TODAS LAS SUBIDAS HAN TERMINADO CON EXITO")
    print_out("=================================================")

    # 4. Sincronizar archivos nuevos/modificados con Cloudflare R2
    try:
        import subir_r2
        print_out("\n>>> SINCRONIZANDO CON CLOUDFLARE R2 >>>\n")
        subir_r2.sync_r2()
    except Exception as e:
        print_out(f"[AVISO] No se pudo sincronizar con Cloudflare R2: {str(e)}")

if __name__ == "__main__":
    main()
