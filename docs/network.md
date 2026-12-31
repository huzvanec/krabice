# Network and ports

Three switches say what a krabice can reach:

| | At first | What |
| --- | --- | --- |
| `internet` | on | All other IPv4 addresses |
| `computer` | off | Your computer, at `169.254.1.2` instead of its usual address |
| `local` | off | Your local network: `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, and `100.64.0.0/10`, which some VPNs use |

IPv6 is always closed. Two lists make exceptions:

```
krabice website net local on                      # a switch
krabice website net allowed add claude            # all sites that an agent or a bundle needs
krabice website net allowed add 192.168.1.20      # always reachable
krabice website net blocked add example.com       # never reachable. This wins over everything
```

`github.com` in a list includes its subdomains.

## Good to know

- With `internet` off, allow the sites of your agent, or it can't answer. Bundles need theirs to download something.
- **Blocking a site by name isn't watertight.** A program that knows its IP address can still reach it. Blocking an IP address or a range is watertight.
- Allowing a site opens its IP addresses, and with them other sites there. This is common with large providers such as Cloudflare.
- Changes also end open connections that are no longer allowed. Only a site that you block by name while `internet` is on needs a restart.
- If your computer gets another address, for example in another Wi-Fi, restart the krabice. Until then, `local` decides about the new address, not `computer`.

## See a web server of the krabice

```
krabice website port add 5173                     # at http://localhost:5173, only on your computer
krabice website port add 5173 --as 8080           # with another number
krabice website port add 5173 --network           # also for your phone, until the krabice stops
```

With `--network`, everyone in your network can open it. Things that need https, such as a phone's camera, don't work this way. T3 itself is never open to the network.

## Let the krabice use a server on your computer

```
krabice website host-port add 5432
```

Programs in the krabice then reach this one port at `localhost:5432`, for example a database. This also works if the server listens only on `127.0.0.1`.
