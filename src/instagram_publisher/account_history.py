"""Remembers which account a name belongs to and links posts from before posts had an account number."""

import sqlite3
from collections.abc import Iterable

from instagram_publisher.constants import ENV_IG_USERNAME, LINK_COMMAND, LOGIN_COMMAND
from instagram_publisher.errors import AppError
from instagram_publisher.models import AccountIdentity, HistoryLink, NameGroup, normalize_username


def quote_names(names: Iterable[str]) -> str:
    """List stored names so that blanks around them are visible."""
    return ", ".join(f"'{name}'" for name in names)


class AccountHistory:
    """Works on the connection of PostStore, which prepares the tables and closes it."""

    def __init__(self, db: sqlite3.Connection) -> None:
        self._db = db

    def register(self, account: AccountIdentity) -> None:
        """Save the current name of an account that Instagram has just confirmed."""
        name = normalize_username(account.username)
        with self._db:
            # Another account may have had this name before; it keeps its row, because its posts refer to it.
            self._db.execute(
                "UPDATE accounts SET username = NULL WHERE username = ? AND account_id <> ?", (name, account.account_id)
            )
            self._db.execute(
                "INSERT INTO accounts (account_id, username) VALUES (?, ?) "
                "ON CONFLICT (account_id) DO UPDATE SET username = excluded.username",
                (account.account_id, name),
            )

    def find(self, username: str) -> AccountIdentity | None:
        """The account that had this name at its last login."""
        row = self._db.execute(
            "SELECT account_id, username FROM accounts WHERE username = ?", (normalize_username(username),)
        ).fetchone()
        return AccountIdentity(*row) if row else None

    def unlinked(self) -> list[NameGroup]:
        """The posts whose account nobody has confirmed yet."""
        return [group for group in self._groups() if group.account_id is None]

    def require_linked(self) -> None:
        """Refuse to go on while the account of any post is unclear: it could be posted again or be missing in a sum."""
        if names := quote_names(group.name for group in self.unlinked()):
            raise AppError(
                f"The database has posts that are not linked to an account yet, stored under: {names}. For each name, "
                f"run `{LOGIN_COMMAND}` with the account that owns the posts, then `{LINK_COMMAND}`"
            )

    def resolve(self, username: str) -> AccountIdentity | None:
        """Resolve the owner for offline operations unless there is no history at all."""
        self.require_linked()
        (has_history,) = self._db.execute(
            "SELECT EXISTS (SELECT 1 FROM posts) OR EXISTS (SELECT 1 FROM reposts) "
            "OR EXISTS (SELECT 1 FROM follower_counts)"
        ).fetchone()
        return self.confirmed(username) if has_history else None

    def preview_link(self, source: str, username: str) -> HistoryLink:
        """Tell what link would do; raise the same errors."""
        target = self.confirmed(username)
        groups = [group for group in self._groups() if normalize_username(group.name) == normalize_username(source)]
        if not groups:
            names = quote_names(group.name for group in self.unlinked()) or "none"
            raise AppError(f"No posts are stored under '{source}'. Names with posts to link: {names}")
        for group in groups:
            if group.account_id not in (None, target.account_id):
                raise AppError(
                    f"Posts stored under '{group.name}' already belong to account {group.account_id}, "
                    f"not to '{target.username}' ({target.account_id}). Nothing was linked"
                )
        # A name has two groups when only some of its posts are linked.
        names_in_order = tuple(dict.fromkeys(group.name for group in groups))
        return HistoryLink(target, names_in_order, sum(group.posts for group in groups if group.account_id is None))

    def link(self, source: str, username: str) -> HistoryLink:
        """Assign all posts stored under source, in any spelling, to the account that is now called username."""
        with self._db:
            # Lock before the check, so that no other process can change the posts in between.
            self._db.execute("BEGIN IMMEDIATE")
            link = self.preview_link(source, username)
            self._db.executemany(
                "UPDATE posts SET account_id = ? WHERE account = ? AND account_id IS NULL",
                [(link.target.account_id, name) for name in link.names],
            )
        return link

    def confirmed(self, username: str) -> AccountIdentity:
        account = self.find(username)
        if account is None:
            raise AppError(f"{ENV_IG_USERNAME} '{username}' has not been confirmed yet. Run `{LOGIN_COMMAND}` once")
        return account

    def _groups(self) -> list[NameGroup]:
        rows = self._db.execute(
            "SELECT account, account_id, COUNT(*) FROM posts GROUP BY account, account_id ORDER BY MIN(rowid)"
        )
        return [NameGroup(*row) for row in rows]
