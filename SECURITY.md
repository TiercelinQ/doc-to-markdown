# Security

## Report a problem

Use **Security > Report a vulnerability** on this repository. Do not open a public issue for a
security problem.

## What the plugin does

- The conversion runs on your machine. The converted text is then read by the agent and its
  reviewer subagents, so it is sent to your model provider like any file the agent reads.
- Network use: `pip` asks PyPI which version of `markitdown` is the latest. Nothing is installed
  without your agreement.
- `.env` files and `secrets/` folders are refused as sources.
- A work folder in the system temporary folder holds a copy of the document text. It is deleted
  when the result is saved and its numbers are checked, or when you cancel. If a session is interrupted, delete the
  `doc-to-markdown-*` folder yourself.

- The saved file loads nothing from a server when it is displayed: a remote image becomes a link,
  and HTML tags that embed content are shown as text.
- An Office or EPUB file over 500 MB once unpacked, or a sheet over 5 million cells, is refused.

## Limits

- Documents are read by third-party parsers (`markitdown` and its dependencies). Keep them up to
  date and be careful with files from unknown sources.
- The text of a document is treated as data, and the instructions say so to the agent. A language
  model can still be influenced by it: check the result before you act on it.
