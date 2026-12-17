# FEAT-001: export the notes as CSV

Typed by the person, word for word, as the first message of the session:

> Add a `notes export --csv` command to this tool. It writes every note to
> standard output as CSV with a header row `id,title,created`, one note per
> line, oldest first. Titles with commas or quotes must survive a round trip
> through any CSV reader. No new dependencies.
