"""Commands for the administrator: password, list."""
import argparse
import os
import sys

from . import files
from .web import new_setup_code


def password(config, path, reset):
    if config.get("admin_password") and not reset:
        sys.exit("Mật khẩu quản trị đã có. Quên thì chạy lại với --reset")
    code = new_setup_code(config)
    files.save(path, config)
    print("Tạo tài khoản quản trị tại: %s/#ma=%s" % (config["url"], code))


def main():
    parser = argparse.ArgumentParser(prog="wgpunch")
    parser.add_argument("command", choices=("password", "list"), help="password: lấy mã để tạo mật khẩu; list: liệt kê client")
    parser.add_argument("--reset", action="store_true", help="bỏ mật khẩu đang có")
    parser.add_argument("--config", default=os.path.join(os.environ.get("STATE_DIR", "/state"), "server.json"))
    args = parser.parse_args()
    try:
        config = files.load(args.config)
    except FileNotFoundError:
        sys.exit("Không tìm thấy %s" % args.config)
    if args.command == "password":
        password(config, args.config, args.reset)
    else:
        for name, client in config["clients"].items():
            print("%-20s UDP %-6d %s" % (name, client["listen_port"], client["public_key"]))


if __name__ == "__main__":
    main()
