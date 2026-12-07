# Code signing the connector installer

Signing stops the "Windows protected your PC" (SmartScreen) warning. It needs a
**code-signing certificate**, which a Certificate Authority issues only after
validating your business identity — there's a cost and a few days' lead time.
Once it's set up, the GitHub build signs every installer automatically; nothing
changes in how you ship it.

## Recommended: Azure Trusted Signing (best value, no USB token)
~US$9.99/month, runs in the build (no hardware token to plug in). Good SmartScreen
reputation because the certs chain to Microsoft. Requires a business that has been
trading 3+ years (Golden Crown qualifies).

**One-time setup:**
1. In the **Azure portal**, create a **Trusted Signing account** (search
   "Trusted Signing"). Pick a region, create a **Certificate profile** of type
   *Public Trust*. You'll complete an **identity validation** (ABN / business
   documents) — this is the part that takes a few days.
2. Note three values: the **endpoint** (e.g. `https://wus2.codesigning.azure.net`),
   the **account name**, and the **certificate profile name**.
3. Create an **App registration** (Microsoft Entra ID) → add a **client secret**,
   and give that app the **Trusted Signing Certificate Profile Signer** role on
   the Trusted Signing account. Note its **tenant ID**, **client ID**, **secret**.

**Then add these to the GitHub repo** (Settings → Secrets and variables → Actions):

Repository **variables**:
| Name | Value |
|------|-------|
| `SIGNING_ENABLED` | `true` |
| `TRUSTED_SIGNING_ENDPOINT` | your endpoint URL |
| `TRUSTED_SIGNING_ACCOUNT` | your account name |
| `TRUSTED_SIGNING_PROFILE` | your certificate profile name |

Repository **secrets**:
| Name | Value |
|------|-------|
| `AZURE_TENANT_ID` | app registration tenant ID |
| `AZURE_CLIENT_ID` | app registration client ID |
| `AZURE_CLIENT_SECRET` | app registration client secret |

That's it. The next build signs `ClearpourSetup.exe` automatically. (Until
`SIGNING_ENABLED` is `true`, the build still runs and publishes an unsigned exe.)

## Alternatives
- **Cloud code-signing cert** (SSL.com, Certum, DigiCert KeyLocker): ~US$200–400/yr,
  key held in the provider's cloud HSM, also works in CI. Pick this if you'd rather
  not use Azure. The signing step in the workflow would be swapped for the
  provider's action — tell me which and I'll wire it.
- **EV certificate + USB token**: strongest instant reputation, but the token can't
  live in a cloud build, so you'd sign on a Windows PC by hand. Not recommended for
  an automated pipeline.

## Note
Signing proves the file is from you and unmodified; it does **not** need renewing
per build, only when the certificate itself expires (usually yearly).
