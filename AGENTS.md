On the device, close Houston only through **Return to Launchpad** (RPC `system.action` with `action=close`) or `src/houston/bin/return_to_launchpad.sh` from the repository root. Let the handoff script terminate Houston’s processes and keep Launchpad, `artemis-kiosk.service`, and the Wayland login session running during Houston tests.

# Houston and Launchpad UI style guide

Apply these conventions when changing the device UI under src/houston or src/launchpad.

## Choosing a value

- Never introduce a native HTML `<select>` or a custom menu with compact, mouse-sized option rows. Styling the trigger alone cannot size the browser’s option rows.
- Avoid native HTML checkboxes (`<input type="checkbox">`) and mouse-sized selection squares. Omit selection when there is only one possible target. For meaningful choices, make the whole labelled row, toggle or button tappable and expose its state visually and to assistive technology.
- Use the app’s `ChoiceStepper` for ordered values or a field that has room to display one choice. Keep the current label visible between the previous and next buttons. Use stable IDs or paths as values when display names can repeat.
- For a few distinct actions or modes, show large labelled buttons together. Follow Houston’s capture Type dialog for icon, label and selected-state treatment.
- Give icon-only buttons accessible names that identify the field and action. Preserve visible keyboard focus, disabled states and touch scrolling. Keep destructive actions behind their own confirmation after selection.

## Device appearance and layout

- Hide native scrollbars and desktop-style scrollbar tracks and thumbs throughout Houston and Launchpad, including dialogs, embedded views and terminals. Keep overflow content swipeable. Show transient notifications over the current view and let players dismiss them by tapping.

- Use solid backgrounds. Never use gradient backgrounds.

- Use the bundled **Creato Display** face (`CreatoDisplay-Black.otf`) for UI text. Inherit it on form controls.
- Use `--app-surface` (#121212) for the page background and existing panel, border and text tokens for hierarchy. Use the established orange highlight (#F15025) and preserve feature-specific colours for states such as LEDs.
- Design for the landscape touchscreen. Give each arrow its own tap target of at least 48 × 48 CSS pixels. Keep controls usable without hover, a hardware keyboard or precise pointer placement.
- Check long filenames, empty and single-choice lists, busy states and the on-screen keyboard at the device viewport. Keep actions reachable and distinguish filenames that share a prefix.
- Use the theme definitions in `src/houston/ui/src/styles/globals.css` and `src/launchpad/ui/src/styles.css`. Audit application sources with `rg -in '<select\b' src/{houston,launchpad}/ui/src`, check for native checkboxes with `rg -in checkbox src/{houston,launchpad}/ui/src`, and exercise changed controls through taps or button clicks.

## Viewport dimensions

- Use only a 1560x720px viewport when previewing or showing the user the UI, as this is the resolution of the screen that Artemis uses

## Capitalisation

- Use Title Case for any title on any UI element - especially, but not limited to dialogs
- Do not correct the capitalisation of user inputted text if it does not conform to this standard

## On Screen Keyboard

- Use the packaged submodule onscreen-keyboard for text input
- Use its designated numpad mode for numerical input
- Ensure that the onscreen-keyboard is always displayed with uniform size and scaling
- Have the keyboard draw over the existing UI, rather than shifting or squishing it
    - The exception to this are dialogs, which should move updwards if their text regions get covered by the OSK.
- Ensure that the keyboard always sits flush against the bottom edge of the viewport without any gap
- The correct size for the keyboard is such that each Alphanumeric key is perfectly square
- Make each key row span the full viewport width. The first and last keys on the bottom row must reach the two bottom corners.

## Release notes

Maintain the repository-root RELEASE_NOTES.md as the device announcement for the upcoming bundle. Whenever a change adds a major feature, alters how a control works or affects existing sounds or archives, add a short player-facing bullet under `# Changes`. Use the names on the touchscreen and say what the player can do or needs to check. Revise the existing bullet when refining the same feature. Remove bullets for changes that will not ship.

Keep the three version lines under `# Version Number` in their existing order and spelling. Update the numbers when preparing a release. The standard bundle filename uses the Artemis-OS number, and Launchpad displays the Houston and Launchpad versions from the same document. For a new release, replace the previous release’s bullets. Use plain Markdown bullets and put version-specific notices here so players read them together after an update.
