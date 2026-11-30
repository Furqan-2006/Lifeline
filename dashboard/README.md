# Lifeline offline replay

From the repository root, build and open the replay for a finished emulation run.

```sh
python3 -m dashboard.build /path/to/run_dir -o replay.html
```

The builder reads `manifest.json`, `plan.json`, `positions.jsonl` and the JSONL log for each node in plan order. It uses Lifeline’s existing identity code. Open `replay.html` directly in a browser. The output contains its data, styles and scripts and works offline.

- Times are measured from the manifest start. The timeline includes recorded activity before the start and after the planned duration. Positions interpolate between logged samples, using planned waypoints for any node without samples.
- A neighbor line appears when either endpoint reports the other as a neighbor. Lines are darker when both endpoints report the relationship.
- Selecting a text or SOS starts playback at that message. The pulses show recorded receptions, including copies later dropped. Rings mark service-layer `DELIVER` events. The text’s ACK time comes from `ACK_RX` for that text ID.
- Text carry waits of five seconds or longer are inferred by matching a buffered copy and its transmission to a recorded reception. For a delivered text, these waits follow the inferred path to delivery.
- Drop markers combine drops by second, node and reason. The sidebar has exact totals for the entire run. A dashed outline identifies nodes named as droppers or the flooder in the manifest.
