# Contributing to ReelDesk

For a bug, include your operating system, Python version, steps using a synthetic MP4, expected result and actual result. Redact all local paths and account details. For potential vulnerabilities, see SECURITY.md.

Keep pull requests focused. Run `python -m unittest -v` and `node --check app.js`. Include a regression test for changes to scheduling, media validation or delivery. The tests build fictional clips and exercise a simulated provider. No contribution needs a real account or public post.

Keep provider writes out of the desktop server. A lost reply must leave a durable job state that prevents an automatic retry. Explain how any new provider confirms destination and delivery.
