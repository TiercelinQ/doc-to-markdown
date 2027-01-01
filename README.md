# doc-to-markdown

[![License: MIT](https://img.shields.io/github/license/TiercelinQ/doc-to-markdown)](LICENSE)
[![Claude Code plugin](https://img.shields.io/badge/Claude_Code-plugin-D97757)](https://code.claude.com/docs/en/plugins/create)
![Plugin version](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FTiercelinQ%2Fdoc-to-markdown%2Fmain%2F.claude-plugin%2Fplugin.json&query=%24.version&label=version&color=blue)
![Python 3.10+](https://img.shields.io/badge/python-%3E%3D3.10-3776AB)

Convert a document to Markdown, then check the result against the source. You get either the full
document or a one-page sheet. It can also repair a `.md` file damaged by a conversion.

The conversion is done by [MarkItDown](https://github.com/microsoft/markitdown), a Microsoft library.

Supported sources: PDF, DOCX, PPTX, XLSX, XLS, CSV, HTML, EPUB and MD.

## Requirements

- Claude Code or Cursor
- Python 3.10 or later with `pip`, available as `python`
- [markitdown](https://github.com/microsoft/markitdown): if it is missing, the skill asks before installing it

Tested on Windows. macOS and Linux have not been tested with an agent; if your system only has
`python3`, make `python` available first.

## Install in Claude Code

```
claude plugin marketplace add TiercelinQ/doc-to-markdown
claude plugin install doc-to-markdown@doc-to-markdown
```

To update:

```
claude plugin marketplace update doc-to-markdown
claude plugin update doc-to-markdown@doc-to-markdown
```

## Install in Cursor

- Teams and Enterprise plans: import this repository as a team marketplace, then install the plugin from **Customize**.
- Any plan: clone this repository into `~/.cursor/plugins/local/doc-to-markdown`, then run **Developer: Reload Window**.

The Cursor files follow the documentation and **have not been tested in the application**. The
reviewer agents ask for the `haiku` model, which is a Claude Code name; what Cursor does with it
is not documented.

## Use

```
/doc-to-markdown:doc-to-markdown report.pdf out summary
```

In Cursor, call `/doc-to-markdown`. Every argument is optional: the skill asks for what is missing.

| Model | Result |
| --- | --- |
| `summary` | In brief, key points, figures and dates, takeaways |
| `reading` | Subject, condensed outline, concepts and definitions |
| `decision` | Stake, decisions, actions, risks |
| `full` | The whole document in Markdown, in its own language |

Sheets are written in the language you use with the agent, 450 words at most. The target folder
must exist.

## How it works

1. Scripts convert the document with `markitdown`, repair what is mechanical (encoding, spaces,
   PDF headings) and compare every word with a second reading of the source.
2. If doubtful passages remain, a reviewer subagent checks them; the agent corrects them and a
   second reviewer verifies, for up to 3 correction rounds.
3. The result is saved in your folder.

Scanned PDF files need OCR first and are refused. Images are not extracted: they are marked
`[image]`. An image on a web server is kept as a link, so that opening the file loads nothing.

## Security

See [SECURITY.md](SECURITY.md).

## Credits

This plugin uses [microsoft/markitdown](https://github.com/microsoft/markitdown) (MIT License,
Copyright (c) Microsoft Corporation) to convert documents. MarkItDown is not bundled here: it is
installed from [PyPI](https://pypi.org/project/markitdown/) on your machine, with your agreement.
For the supported formats and conversion problems of the library itself, see its repository.

This is an independent project, not affiliated with or endorsed by Microsoft.

## License

MIT
