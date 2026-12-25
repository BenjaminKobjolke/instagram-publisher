"""The login of every command that works with the stored posts."""

from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import AccountIdentity
from instagram_publisher.store import PostStore


def log_in(client: InstagramClient, store: PostStore) -> AccountIdentity:
    """Log in, remember the current name of the account and return it; nothing is sent while posts are unlinked."""
    store.history.require_linked()
    client.login()
    account = client.verified_account
    store.history.register(account)
    return account
