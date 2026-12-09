local tr = noctalia.tr
local reviewId
local approved = false
local sequence = 0

local function render(view)
  local pending = view and view.pending
  if not pending or not view.reviewOnOutputs then
    layer.render(ui.column({}, {}))
    return
  end
  if reviewId ~= pending.id then reviewId, approved = pending.id, false end
  local paths = pending.approvals or {}
  local seconds = pending.remaining or 0
  local ready = view.status ~= "applying" and seconds > 0
  local function send(action)
    sequence += 1
    noctalia.state.set("displayCommand", { action = action, sequence = sequence,
      payload = { id = pending.id, approved = approved } })
  end
  local children = {
    ui.row({ gap = 8, align = "center" }, {
      ui.glyph({ name = "device-desktop", size = 18, color = "primary" }),
      ui.label({ text = tr("status.preview"), fontWeight = "bold", flexGrow = 1 }),
      ui.label({ text = tr("revert_in") .. " " .. tostring(seconds) .. " s", color = "on_surface_variant" }),
    }),
  }
  if #paths > 0 then
    table.insert(children, ui.label({ text = tr("append_to"), fontWeight = "semibold" }))
    table.insert(children, ui.label({ text = table.concat(paths, "\n"), maxLines = 4, color = "on_surface_variant" }))
    table.insert(children, ui.row({ gap = 8, align = "center" }, {
      ui.label({ text = tr("allow_additions"), flexGrow = 1 }),
      ui.toggle({ checked = approved, enabled = ready, onChange = function(value)
        approved = value == "true"
        render(view)
      end }),
    }))
  end
  table.insert(children, ui.progress({ height = 3, radius = 2, progress = math.clamp(seconds / 15, 0, 1),
    fill = "primary", track = "outline_variant/0.35" }))
  table.insert(children, ui.row({ gap = 8, justify = "end" }, {
    ui.button({ text = tr("restore"), controlSize = "sm", enabled = ready, onClick = function() send("restore") end }),
    ui.button({ text = tr("keep"), controlSize = "sm", variant = "primary", enabled = ready and (#paths == 0 or approved),
      onClick = function() send("keep") end }),
  }))
  layer.render(ui.column({ gap = 9, padding = 14, radius = 14, fill = "surface_container",
    border = "outline_variant", borderWidth = 1 }, children))
end

noctalia.state.watch("displayView", render)
render(noctalia.state.get("displayView"))
