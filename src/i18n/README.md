# Device Languages

Houston and Launchpad load the device language before mounting their React components. Launchpad saves the choice in the Houston data directory under `state/device/language`. Each app reads it through its own same-origin HTTP server.

To add a language, add its JSON catalogue under `locales`, then import and register it in `index.ts` with its native display name, flag, translated preview notice and Apply label. Each app loads only the selected catalogue. Both applications and the Languages dialog use that registry. The English source is the message key. Preserve numbered placeholders such as `{0}` when translating, and reorder them when the language requires it. Missing entries fall back to English.

The Vite plugin marks literal interface copy, including common captions, choice labels and accessibility attributes. For copy supplied by a service or assembled outside JSX, call `translate` at the presentation boundary. Pass user-provided names and filenames as arguments, for example `translate('Remove {0}', filename)`. Keep stored values, protocol messages and navigation identifiers independent of translated labels.

Additional keyboard layouts belong in the packaged on-screen keyboard. The French keyboard uses AZERTY and the German keyboard uses QWERTZ. The Portuguese, Spanish, French, German, Dutch and Romanian keyboards include an accent layer.
