# Test fixtures

* `v18_instance/`: a BananaWiki 1.8.0 instance that started as a 1.4 wiki (see its README).
* `bananawiki-1.8.0.sqlite3`: a new wiki database exactly as BananaWiki 1.8.0 created it (schema 19).
  The tests of migrations 20 and later start from it.
* `hosting-1.8.0.sqlite3`: a new hosting portal database as BananaWiki 1.8.0 created it (schema 11).
* `eggs-vectors.json`: the `banana-eggs/v1` cases every BananaSuite copy of the egg rules must agree on.
  BananaChat and BananaGit hold identical copies.
