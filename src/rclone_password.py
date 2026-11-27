"""rclone password-command helper; stdout is consumed only by rclone."""
from keychain_setup import read
from settings import RCLONE_CONFIG_SERVICE


if __name__ == "__main__":
    print(read(RCLONE_CONFIG_SERVICE), end="")
