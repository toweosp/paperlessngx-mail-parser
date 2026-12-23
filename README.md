# Custom e-mail parser for Paperless-ngx

 This parser is based on the default e-mail parser of Paperless-ngx and can be used as an alternative to it.

## Features
* If consumption scope isn't EVERYTHING (i.e. parse mail and attachments separately) include attachments in the archived document where possible. If an attachment can't be converted to pdf, include a corresponding note in the archived version. Signature attachments (mime type: application/x-pkcs7-signature) are always excluded.

* Place a header in front of the pdf containing the text version of the e-mail as well as in front of the html-version.

* Only include either the text or html version of the e-mail in the archived document. The PDF-Layout values for Paperless-ngx PdfLayout.TEXT_HTML and PdfLayout.HTML_TEXT are therefore interpreted as "if available, use text, else use html version" resp. "if available, use html, else use text version".

* Preserve original html e-mail content as far as possible. PDF/A version is created using ghostscript preserving links included in the e-mail.

* Extract text, html and attachments of opaque signed S/MIME e-mails (`smime.p7m`). Their attachments are always included in the archived document, even if consumption scope is EVERYTHING, as Paperless-ngx can't consume them separately. The signature is **not** verified. Encrypted e-mails are not supported.

## Prerequisites
* Paperless-ngx version 3

* Ghostscript (`gs`) must be available in `PATH`. It is used for creating the PDF/A version of the archived file if requested, see 

    https://docs.paperless-ngx.com/configuration/#PAPERLESS_OCR_COLOR_CONVERSION_STRATEGY

## Installation
`pip install paperlessngx-mail-parser`

For docker based installations use custom container initialization as described here: https://docs.paperless-ngx.com/advanced_usage/#custom-container-initialization

Place a script with the following content in the directory for your container initialization scripts and make it executable:

```
#!/bin/bash
pip install paperlessngx-mail-parser
```
