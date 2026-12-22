# GoChato back office

The local prototype exposes the bilingual owner and expert interfaces through FastAPI and Jinja. You can inspect the styling and run the application tests without model or email credentials.

From the repository root, with Python 3.10 or later:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r backoffice/requirements.txt
.venv/bin/python -m backoffice.app
```

Open the [English style guide](http://127.0.0.1:8000/styleguide?lang=en) or the [public workflow demo](https://maynenichollsnicolas.github.io/gochato-digitaltwins/). The prototype starts on localhost and creates development account and runtime files under the ignored `backoffice/data/` directory. Use the static demo for a walkthrough with an example plan. The live agent runtime, expert method inputs, and historical workspaces are outside the standalone setup.

## Tests

```sh
.venv/bin/python -m unittest discover -s backoffice/tests -t .
```

The fixtures create isolated fictional stores and exercise access by role, approved and draft documents, and the owner and expert workspace.
