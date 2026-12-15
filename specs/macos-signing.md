# macOS release signing

`scripts/macos-signing.mjs` owns the signing policy. `ZCODE_MAC_SIGN_MODE` accepts only `adhoc` (default, no Apple account) or `developer-id`. Legacy `ZCODE_ENABLE_MAC_SIGN=1` requires developer-id; contradictory flags fail. Other platforms are unaffected.

- Community: electron-builder signs the final app and nested code locally. Strict deep verification and matching app identifier are required before archiving. This does not confer Gatekeeper trust or guarantee persistence of privacy grants.
- Official: require a Developer ID Application identity and notarytool keychain profile. Signed hardened app → verify → submit temporary ZIP → staple and assess app → build ZIP and signed DMG → verify, notarize, staple and assess DMG. Only ZIP participates in official updater metadata; stapling changes DMG bytes. Any failure aborts the release; never publish partial output or downgrade to ad-hoc.
- Acceptance: exercise both modes and failure paths without credentials, check a real local app with codesign, and verify an official build on a Mac with Developer ID before public distribution. Never modify the running installation or user privacy settings during packaging.
