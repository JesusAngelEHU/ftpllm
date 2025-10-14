#!/usr/bin/env python3
# main.py - FTPLLM main server that delegates responses to ftp_simulator
import socket
import threading
import uuid
import logging
from logger import new_session, log_auth, log_command, log_disconnect, log_error
from ftp_simulator import handle_ftp_command  # your modular simulator

logging.getLogger().setLevel(logging.INFO)

BANNER = "220 (ftpllm FTP server ready)\r\n"

def recv_line(client):
    buf = bytearray()
    while True:
        try:
            chunk = client.recv(1024)
        except ConnectionResetError:
            return ""
        if not chunk:
            # EOF
            if not buf:
                return ""
            break
        buf.extend(chunk)
        # busca CRLF o LF
        if b"\r\n" in buf:
            line, rest = buf.split(b"\r\n", 1)
            # dejar el resto en el socket no es trivial; asumimos que cliente envía línea por línea
            return line.decode(errors="ignore")
        if b"\n" in buf:
            line, rest = buf.split(b"\n", 1)
            return line.decode(errors="ignore")
        # else: seguir leyendo
    return buf.decode(errors="ignore")

def handle_client(client, addr):
    session_id = str(uuid.uuid4())
    username = ""
    authenticated = False
    session_history = ""  # acumulamos historial para contexto LLM/simulador

    try:
        local_ip, local_port = client.getsockname()
        new_session(session_id, addr[0], addr[1], local_port)
        # enviar banner inicial
        try:
            client.sendall(BANNER.encode())
        except Exception as e:
            log_error(session_id, "Failed to send banner", {"exception": str(e)})
            client.close()
            return

        while True:
            # recibir una línea de comando del cliente
            line = recv_line(client)
            if line == "":
                # cliente cerró la conexión
                break

            raw = line.strip()
            if not raw:
                # si línea vacía, ignorar
                continue

            # actualizar historial y log
            session_history += raw + "\n"
            try:
                log_command(session_id, raw)
            except Exception:
                # no bloquear si log falla
                pass

            # delegar en el simulador modular para obtener la respuesta (incluye CRLF)
            try:
                resp = handle_ftp_command(raw, session_id, session_history, username,control_sock=client)
            except Exception as e:
                log_error(session_id, "ftp_simulator failed", {"exception": str(e)})
                resp = "421 Service error, closing control connection.\r\n"
                
            # enviar la respuesta tal cual (ftp_simulator debe devolver CRLF-terminated text)
            try:
                if resp is None:
                    resp = ""
                # asegurar bytes
                if isinstance(resp, str):
                    client.sendall(resp.encode())
                else:
                    client.sendall(bytes(resp))
            except Exception as e:
                log_error(session_id, "Failed to send response to client", {"exception": str(e)})
                break

            # si el response indica login exitoso (230) => marcar autenticado
            try:
                if isinstance(resp, str) and resp.startswith("230"):
                    authenticated = True
                    # Si el username no estaba establecido, intentar extraer de historial (last USER)
                    # buscar la última línea USER en session_history
                    for ln in reversed(session_history.splitlines()):
                        if ln.upper().startswith("USER "):
                            username = ln.split(" ", 1)[1].strip()
                            break
                    # registrar éxito si no lo hizo already (ftp_simulator may have logged)
                    try:
                        log_auth(session_id, username or "", "<hidden>", True)
                    except Exception:
                        pass

            except Exception:
                pass

            # Si el comando fue QUIT y el simulador lo gestionó, puede haber cerrado sesión
            if isinstance(resp, str) and resp.startswith("221"):
                break

    except Exception as e:
        log_error(
            session_id=session_id,
            error="Unexpected error in FTP handle_client",
            context={"src_ip": addr[0], "src_port": addr[1], "reason": str(e)},
        )
    finally:
        # intentar limpiar contador de auth si el módulo exporta la función o variable interna
        try:
            # ftp_simulator._reset_auth_attempts(session_id) if exists
            import ftp_simulator
            if hasattr(ftp_simulator, "_reset_auth_attempts"):
                try:
                    ftp_simulator._reset_auth_attempts(session_id)
                except Exception:
                    pass
        except Exception:
            pass

        try:
            log_disconnect(session_id)
        except Exception:
            pass

        try:
            client.close()
        except Exception:
            pass


def start_server(host="0.0.0.0", port=21):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, port))
    sock.listen(100)
    print(f"FTPLLM listening on {host}:{port}")
    while True:
        client, addr = sock.accept()
        threading.Thread(target=handle_client, args=(client, addr), daemon=True).start()


if __name__ == "__main__":
    start_server()
