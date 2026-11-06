# cinter/scheduling/spawn_worker.py
import os, sys

def main():
    # argv: <py> spawn_worker.py <venv_python> <worker_script> <base_dir> <log_path>
    venv_py = sys.argv[1]
    worker_py = sys.argv[2]
    base_dir = sys.argv[3]
    log_path = sys.argv[4]

    # Ensure imports
    env = os.environ.copy()
    env["PYTHONPATH"] = base_dir + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")

    # Double-fork detach
    pid = os.fork()
    if pid > 0:
        os._exit(0)  # parent exits immediately

    os.setsid()     # new session (this call is inside child python, not preexec_fn)
    pid2 = os.fork()
    if pid2 > 0:
        os._exit(0)  # first child exits

    os.chdir(base_dir)

    # Redirect stdio to log
    fd = os.open(log_path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o644)
    os.dup2(fd, 1)
    os.dup2(fd, 2)
    devnull = os.open("/dev/null", os.O_RDONLY)
    os.dup2(devnull, 0)

    # Exec the real worker using the venv python
    os.execve(venv_py, [venv_py, worker_py], env)

if __name__ == "__main__":
    main()
