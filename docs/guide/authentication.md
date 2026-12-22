# Authentication

opengwaspy calls the **OpenGWAS Gateway**, `https://api.opengwas.io/ogdb`. The Gateway signs you in with an **OpenGWAS token**, applies your allowance, and passes your queries to the Data API.

## Sign in

Run this once, in a terminal:

```bash
opengwaspy login
```

It opens your [OpenGWAS profile](https://api.opengwas.io/profile/) in a browser. Sign in there, make a token, copy it, and paste it at the prompt. Your input is not shown. opengwaspy then:

1. checks that the token is an OpenGWAS token that hasn't expired;
2. checks that the Gateway accepts it, by asking who you are;
3. saves it in your user config file, readable only by you (mode 0600).

Later sessions sign in with the saved token, so there is nothing to set in your code:

```python
import opengwaspy as og

og.user()  # who the Gateway takes you to be
og.tophits("OGS-00006:GCST90199621")
```

In Python or Jupyter, `og.login()` does the same as `opengwaspy login`.

**Tokens last 14 days.** When your token has 2 days left, opengwaspy warns you once. After it expires, opengwaspy refuses to send it, and tells you to run `opengwaspy login` again. Making a new token on your profile revokes the old one, everywhere you saved it.

### Save the token in one project only

To save the token in the current project instead of your user config file:

```bash
opengwaspy login --local
```

This writes `OPENGWAS_JWT=...` to `.env` in the current directory, with mode 0600, and keeps any other lines in it. opengwaspy reads the `.env` in the directory you run Python from. Keep `.env` out of version control: opengwaspy warns if git does not ignore it.

### Other commands

| Command | What it does |
|---|---|
| `opengwaspy login` | Open your profile, check the pasted token, and save it in your user config file |
| `opengwaspy login --local` | The same, but save it to `./.env` |
| `opengwaspy login --no-browser` | Print the profile page's address instead of opening it (for remote machines) |
| `opengwaspy login < token.txt` | Read the token from a pipe, for scripts |
| `opengwaspy auth` | Show the API URL, the kind of credential, where it came from and when it expires |
| `opengwaspy auth --check` | The same, and ask the API who you are |
| `opengwaspy logout` (`--local`) | Remove the saved token |

The token is never printed, logged, or shown in `repr`.

## Where settings come from

Each setting is taken from the first of these that has it:

1. the arguments you pass to `og.configure()` or `og.Client()`;
2. the environment;
3. the `.env` file in the current directory (only its `OPENGWAS_*` lines);
4. your user config file;
5. the defaults: the Gateway, and no credential.

| Setting | Argument | Environment and `.env` | Config file |
|---|---|---|---|
| API URL | `url=` | `OPENGWAS_URL` | `url` |
| Named URL | `profile=` | `OPENGWAS_PROFILE` | `profile` |
| OpenGWAS token | `jwt=` | `OPENGWAS_JWT` | `jwt` |
| Data API developer key | `token=` | `OPENGWAS_TOKEN` | `token` |

**The user config file** is TOML. It lives in `~/.config/opengwaspy/config.toml` on Linux, `~/Library/Application Support/opengwaspy/config.toml` on macOS, and `%APPDATA%\opengwaspy\config.toml` on Windows. Set `$OPENGWAS_CONFIG` to use another path.

```toml
jwt = "ey..."
```

opengwaspy warns if a file holding a credential can be read by others. Set only one credential (an OpenGWAS token or a developer key) at each level. A setting at a higher level wins, so a token in the environment overrides a saved one. `opengwaspy auth` shows which credential is in use.

```python
og.configure(jwt="ey...")  # this session only
client = og.Client(url="https://test.api.opengwas.io/ogdb", jwt="ey...")
og.tophits("OGS-00006:GCST90199621", client=client)
```

## Developers: a Data API developer key

Developers of opengwaspy and the Data API call the **Data API itself**, with a developer key issued by its operators. Each key has its own share of the queue. Set the Data API's URL and the key, in the environment or in the project's `.env`:

```bash
OPENGWAS_URL=http://host.lima.internal:6433
OPENGWAS_TOKEN=...                  # the developer key
```

A developer key always needs `OPENGWAS_URL`. Without it, opengwaspy raises `ConfigError` rather than send the key to the Gateway.

## Allowance and errors

The Gateway gives each user an allowance per 10 minutes. When it runs out, opengwaspy waits for it to reset if that is soon. Otherwise it raises `RateLimitError`, saying when it resets. `og.get_client().transport.allowance` gives what is left.

When the Gateway refuses your token, opengwaspy raises `AuthError` (401). The error gives the Gateway's reason, and says how to get a new token. The Gateway refuses a token that has expired or that a newer token has replaced.

Sign-in is handled by an authentication provider (`OpenGWASToken`, `DeveloperKey`). A later sign-in flow, such as a browser login that renews itself, will be a new provider, so your code will not need to change.
