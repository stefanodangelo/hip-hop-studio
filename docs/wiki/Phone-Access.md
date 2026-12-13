# Phone access

Use the app from a phone on the same Wi-Fi. The computer still does all the work.

```
uv run hhs serve --lan
```

On Windows: `scripts\startup\launch_api.ps1 -Lan`.

The command prints two links. Open the second one on the phone. It ends in `?token=...`, which is the **access token**, a password built into the link. The phone remembers it for 30 days.

A new token is made at every start. To keep the same link, set `HHS_ACCESS_TOKEN` in `.env`.

If Windows asks about the firewall, allow Python for **private networks only**.

> [!WARNING]
> The connection is plain `http`, so someone who can watch your network traffic can read the link. Use it on your home network only.

![The Edit screen on a narrow display](images/phone.png)

On a phone the timeline scrolls sideways, and the inspector sits below it.
