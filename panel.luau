local view, draft = {}, {}
local selected, anchor, profile = nil, nil, nil
local profileName, chosenInternal = "", nil
local tab = "displays"
local revision, sequence = 0, 0
local opened, approved = false, false
local localError = nil
local render
local tr = noctalia.tr
local transforms = { "normal", "90", "180", "270" }

local function send(action, request)
  sequence += 1
  request = request or {}
  request.action, request.sequence = action, sequence
  noctalia.state.set("displayCommand", request)
end

local function sortedKeys(t)
  local keys = {}
  for key in pairs(t) do table.insert(keys, key) end
  table.sort(keys)
  return keys
end

local function button(label, callback, enabled, primary)
  return ui.button({ text = label, onClick = callback, enabled = enabled ~= false,
    variant = primary and "primary" or "default", controlSize = "sm" })
end

local function label(text)
  return ui.label({ text = text, maxLines = 4 })
end

local function muted(text)
  return ui.label({ text = text, color = "on_surface_variant", fontSize = 12, maxLines = 4 })
end

local function section(title, content)
  return ui.column({ gap = 7 }, {
    ui.label({ text = title, fontWeight = "semibold", fontSize = 13 }),
    content,
  })
end

local function card(children)
  return ui.column({ gap = 7, padding = 12, radius = 12, fill = "surface_container" }, children)
end

local function iconButton(glyph, tooltip, callback, enabled)
  return ui.button({ glyph = glyph, tooltip = tooltip, onClick = callback,
    enabled = enabled ~= false, variant = "ghost", width = 34, height = 34 })
end

local function input(key, value, callback, width, placeholder)
  return ui.input({ key = key .. tostring(revision), value = tostring(value or ""),
    width = width, flexGrow = width and 0 or 1, placeholder = placeholder, controlSize = "sm", onChange = callback })
end

local function select(options, selectedIndex, callback, width)
  return ui.select({ options = options, selectedIndex = selectedIndex, onChange = callback,
    width = width, flexGrow = width and 0 or 1, controlSize = "sm" })
end

local function row(children)
  return ui.row({ gap = 8, align = "center" }, children)
end

local function field(title, control)
  return row({ ui.label({ text = title, flexGrow = 1 }), control })
end

local function modeString(mode)
  return string.format("%dx%d@%d.%03d", mode.width, mode.height,
    math.floor(mode.refresh_rate / 1000), mode.refresh_rate % 1000)
end

local function choose(name)
  selected, anchor, localError = name, nil, nil
  revision += 1
  render()
end

local function draftFor(name)
  if not draft[name] then draft[name] = {} end
  return draft[name]
end

local function edit(name, key, value)
  draftFor(name)[key] = value
  localError = nil
end

local function positionX(old)
  if old.x ~= nil then return old.x end
  local right = nil
  for _, state in pairs(view.current) do
    if state.enabled then right = math.max(right or -math.huge, state.x + state.width) end
  end
  return right or 0
end

local function geometry(name)
  local old = view.current[name]
  local editState = draft[name] or {}
  local mode = editState.mode or old.mode
  local w, h
  for _, candidate in ipairs(view.detected[name].modes) do
    if modeString(candidate) == mode then w, h = candidate.width, candidate.height; break end
  end
  if not w then
    for _, candidate in ipairs(view.detected[name].modes) do
      if not w or candidate.is_preferred then w, h = candidate.width, candidate.height end
      if candidate.is_preferred then break end
    end
  end
  if not w then return nil end
  local scale = tonumber(editState.scale or old.scale or 1)
  if not scale or scale < 0.001 or scale > 10 then return nil end
  local transform = editState.transform or old.transform
  if transform == "90" or transform == "270" or transform == "flipped-90" or transform == "flipped-270" then w, h = h, w end
  return { x = tonumber(editState.x or positionX(old)), y = tonumber(editState.y or old.y or 0),
    width = math.floor(w / scale + .5), height = math.floor(h / scale + .5) }
end

local function align(side)
  local a, b = geometry(selected), anchor and geometry(anchor)
  if not a or not b or not b.x or not b.y then localError = "invalid_input"; render(); return end
  local x, y = b.x, b.y
  if side == "left" then x -= a.width end
  if side == "right" then x += b.width end
  if side == "above" then y -= a.height end
  if side == "below" then y += b.height end
  edit(selected, "x", x)
  edit(selected, "y", y)
  revision += 1
  render()
end

local function preview()
  local edits = {}
  for name, fields in pairs(draft) do
    if view.detected[name] then
      edits[name] = table.clone(fields)
      for _, key in ipairs({ "scale", "x", "y" }) do
        if fields[key] ~= nil then
          local number = tonumber(fields[key])
          if not number then localError = "invalid_input"; render(); return end
          edits[name][key] = number
        end
      end
      if fields.enabled == nil then edits[name].enabled = view.current[name].enabled end
    end
  end
  send("preview", { payload = edits })
end

local function diagram(names)
  local items = {}
  local minX, maxX, maxHeight = math.huge, -math.huge, 0
  for _, name in ipairs(names) do
    local old = view.current[name]
    local fields = draft[name] or {}
    local enabled = if fields.enabled == nil then old.enabled else fields.enabled
    local state = enabled and geometry(name)
    if state and state.x and state.y and math.abs(state.x) < 2^31 and math.abs(state.y) < 2^31 then
      minX, maxX = math.min(minX, state.x), math.max(maxX, state.x + state.width)
      maxHeight = math.max(maxHeight, state.height)
      table.insert(items, { name = name, state = state })
    end
  end
  table.sort(items, function(a, b)
    if a.state.y == b.state.y then return a.state.x < b.state.x end
    return a.state.y < b.state.y
  end)
  if #items == 0 then return card({ muted(tr("no_enabled")) }) end
  local scale = math.min(90 / math.max(1, maxHeight), 474 / math.max(1, maxX - minX))
  local bands = {}
  local y, x, cells
  for _, item in ipairs(items) do
    local state, name = item.state, item.name
    if y ~= state.y or state.x < x then
      if cells then table.insert(bands, ui.row({ align = "start", justify = "center" }, cells)) end
      cells, y, x = {}, state.y, minX
    end
    local offset = (state.x - x) * scale
    if offset > 0 then table.insert(cells, ui.spacer({ width = offset })) end
    local width = math.max(2, state.width * scale)
    local height = math.max(2, state.height * scale)
    local active = name == selected
    local children = {}
    if width >= 54 and height >= 25 then
      table.insert(children, ui.label({ text = name, fontSize = 11, fontWeight = "semibold",
        color = active and "on_primary_container" or "on_surface" }))
    end
    if width >= 105 and height >= 45 then
      table.insert(children, ui.label({ text = string.format("%d × %d", state.width, state.height),
        fontSize = 10, color = active and "on_primary_container" or "on_surface_variant" }))
    end
    table.insert(cells, ui.column({ key = "monitor-" .. name, width = width, height = height,
      radius = 7, gap = 3, justify = "center", align = "center", borderWidth = 1,
      border = active and "primary" or "outline_variant",
      fill = active and "primary_container" or "surface",
      tooltip = width < 54 and name or nil,
      onClick = function() choose(name) end,
    }, children))
    x = state.x + state.width
  end
  table.insert(bands, ui.row({ align = "start", justify = "center" }, cells))
  return card(bands)
end

local function modeControls(name, output, old, fields)
  local sizes, bySize, activeSize, activeRate = {}, {}, 1, 1
  local active = fields.mode or old.mode
  if not active then
    for _, mode in ipairs(output.modes) do
      if not active or mode.is_preferred then active = modeString(mode) end
      if mode.is_preferred then break end
    end
  end
  for _, mode in ipairs(output.modes) do
    local size = string.format("%d × %d", mode.width, mode.height)
    if not bySize[size] then
      bySize[size] = { index = #sizes + 1, values = {}, labels = {}, seen = {} }
      table.insert(sizes, size)
    end
    local group, value = bySize[size], modeString(mode)
    if not group.seen[value] then
      group.seen[value] = true
      table.insert(group.values, value)
      table.insert(group.labels, string.format("%.3f Hz", mode.refresh_rate / 1000))
      if mode.is_preferred then group.preferred = #group.values end
      if value == active then activeSize, activeRate = group.index, #group.values end
    end
  end
  if #sizes == 0 then return { muted(tr("no_modes")) } end
  local rates = bySize[sizes[activeSize]]
  return {
    field(tr("resolution"), select(sizes, activeSize - 1, function(i)
      local group = bySize[sizes[tonumber(i) + 1]]
      if group then edit(name, "mode", group.values[group.preferred or 1]); render() end
    end, 210)),
    field(tr("refresh_rate"), select(rates.labels, activeRate - 1, function(i)
      edit(name, "mode", rates.values[tonumber(i) + 1]); render()
    end, 210)),
  }
end

local function details(name, names)
  local output, old = view.detected[name], view.current[name]
  local fields = draft[name] or {}
  local enabled = if fields.enabled == nil then old.enabled else fields.enabled
  local identity = {}
  if output.make and output.make ~= "" then table.insert(identity, output.make) end
  if output.model and output.model ~= "" then table.insert(identity, output.model) end
  if output.serial and output.serial ~= "" then table.insert(identity, output.serial) end
  local identityText = #identity > 0 and table.concat(identity, " · ") or tr("unknown")
  local settings = {
    row({ ui.glyph({ name = "device-desktop", size = 20, color = "primary" }),
      ui.column({ flexGrow = 1, gap = 2, tooltip = not output.serial and tr("no_serial") or nil },
        { label(name), muted(identityText) }),
      ui.toggle({ checked = enabled, onChange = function(value)
        edit(name, "enabled", value == "true"); render()
      end }) }),
  }
  local children = { section(tr("arrangement"), diagram(names)) }
  if #names > 1 then
    local options = {}
    for _, connector in ipairs(names) do
      local live = view.current[connector]
      table.insert(options, connector .. (live.enabled and "" or " · " .. tr("off")))
    end
    table.insert(children, field(tr("selected_display"), select(options, (table.find(names, name) or 1) - 1,
      function(i) choose(names[tonumber(i) + 1]) end, 210)))
  end
  if enabled then
    for _, control in ipairs(modeControls(name, output, old, fields)) do table.insert(settings, control) end
    table.insert(settings, field(tr("scale"), input("scale", fields.scale or old.scale or 1,
      function(value) edit(name, "scale", value); render() end, 104)))
    local angle = table.find(transforms, fields.transform or old.transform or "normal")
    if angle then
      table.insert(settings, field(tr("rotation"), select({ "0°", "90°", "180°", "270°" }, angle - 1,
        function(i) edit(name, "transform", transforms[tonumber(i) + 1]); render() end, 104)))
    end
    if output.vrr_supported then
      local vrr = if fields.vrr == nil then old.vrr else fields.vrr
      table.insert(settings, field(tr("vrr"), ui.toggle({ checked = vrr == true, onChange = function(value)
        edit(name, "vrr", value == "true"); render()
      end })))
    end
  end
  table.insert(children, section(tr("monitor"), card(settings)))
  if enabled then
    local pos = row({ label("X"), input("x", fields.x or positionX(old), function(value) edit(name, "x", value); render() end, 84),
      label("Y"), input("y", fields.y or old.y or 0, function(value) edit(name, "y", value); render() end, 84) })
    local placement = { field(tr("coordinates"), pos) }
    local anchors = {}
    for _, other in ipairs(names) do
      if other ~= name and view.current[other].enabled and (draft[other] or {}).enabled ~= false then
        table.insert(anchors, other)
      end
    end
    if #anchors > 0 then
      anchor = table.find(anchors, anchor) and anchor or anchors[1]
      table.insert(placement, field(tr("relative_to"), select(anchors, table.find(anchors, anchor) - 1, function(i)
        anchor = anchors[tonumber(i) + 1]; render()
      end, 210)))
      local directions = {}
      for _, side in ipairs({ "left", "right", "above", "below" }) do
        table.insert(directions, button(tr(side), function() align(side) end))
      end
      table.insert(placement, ui.row({ gap = 7, justify = "end" }, directions))
    end
    table.insert(children, section(tr("position"), card(placement)))
  end
  return children
end

local function profiles(names)
  local list = { "internal", "external", "extend" }
  local options = { tr("internal"), tr("external"), tr("extend") }
  for _, key in ipairs(sortedKeys(view.profiles or {})) do
    table.insert(list, key)
    table.insert(options, key)
  end
  local index = table.find(list, profile) or 1
  local custom = index > 3
  local children = { row({
    select(options, index - 1, function(i) profile = list[tonumber(i) + 1]; render() end),
    button(tr("apply_profile"), function() send("profile", { name = list[index], internal = chosenInternal }) end),
  }) }
  if view.status == "choose_internal" and #names > 0 then
    local chosen = table.find(names, chosenInternal) or 1
    table.insert(children, row({ label(tr("choose_internal")), select(names, chosen - 1, function(i)
      chosenInternal = names[tonumber(i) + 1]
    end), button(tr("use_display"), function()
      send("profile", { name = list[index], internal = chosenInternal or names[chosen] })
    end) }))
  end
  if view.activeProfile then table.insert(children, label(tr("active_profile") .. " · " ..
    ((view.activeProfile == "internal" or view.activeProfile == "external" or view.activeProfile == "extend")
      and tr(view.activeProfile) or view.activeProfile))) end
  table.insert(children, row({ input("profile-name", profileName, function(value) profileName = value end, nil, tr("profile_name")),
    button(tr("save_profile"), function() send("saveProfile", { name = profileName }) end) }))
  if custom then
    table.insert(children, row({
      button(tr("overwrite_profile"), function() send("saveProfile", { name = list[index], old = list[index] }) end),
      button(tr("rename_profile"), function() send("renameProfile", { name = profileName, old = list[index] }) end),
      button(tr("delete_profile"), function() send("deleteProfile", { old = list[index] }) end),
    }))
  end
  return section(tr("profiles"), card(children))
end

local function previewActions(pending)
  local waiting = view.status ~= "applying"
  local allowed = #(pending.approvals or {}) == 0 or approved
  local seconds = pending.remaining or 0
  return ui.column({ gap = 7, padding = 10, radius = 10, fill = "surface_container" }, {
    row({ ui.glyph({ name = "clock", size = 16, color = "primary" }),
      ui.label({ text = tr("revert_in") .. " " .. tostring(seconds) .. " s", flexGrow = 1, fontWeight = "semibold" }),
      button(tr("restore"), function() send("restore", { payload = { id = pending.id } }) end, waiting),
      button(tr("keep"), function() send("keep", { payload = { id = pending.id, approved = approved } }) end,
        waiting and allowed, true),
    }),
    ui.progress({ height = 3, radius = 2, progress = math.clamp(seconds / 15, 0, 1),
      fill = "primary", track = "outline_variant/0.35" }),
  })
end

render = function()
  if not opened then return end
  local names = sortedKeys(view.detected or {})
  if not selected or not (view.detected or {})[selected] then selected = names[1] end
  local pending = view.pending
  local busy = view.status == "applying"
  local children = {}
  if pending then
    table.insert(children, section(tr("arrangement"), diagram(names)))
    if selected and view.current[selected].enabled then
      local state = view.current[selected]
      table.insert(children, card({ label(selected),
        muted(string.format("%s · %s× · X %d · Y %d", state.mode, state.scale, state.x, state.y)) }))
    end
    if #(pending.approvals or {}) > 0 then
      table.insert(children, card({ label(tr("append_to")), muted(table.concat(pending.approvals, "\n")),
        field(tr("allow_additions"), ui.toggle({ checked = approved, enabled = not busy,
          onChange = function(value) approved = value == "true"; render() end })) }))
    end
  elseif #names == 0 then
    table.insert(children, card({ label(tr("no_outputs")) }))
  elseif busy then
    table.insert(children, card({ label(tr("status.applying")) }))
  elseif tab == "profiles" then
    table.insert(children, profiles(names))
  else
    children = details(selected, names)
  end
  local status = localError or view.status
  if status and status ~= "ready" and status ~= "preview" and status ~= "applying" then
    local messages = { label(tr("status." .. status)) }
    if view.detail and view.detail ~= "" then table.insert(messages, muted(view.detail)) end
    table.insert(children, 1, card(messages))
  end
  if view.profileMismatch and view.profileMismatch ~= "" then
    table.insert(children, muted(tr("unmatched") .. " " .. view.profileMismatch))
  end
  local toolbar = {
    ui.glyph({ name = "device-desktop", size = 19, color = "primary" }),
    ui.label({ text = tr("title"), flexGrow = 1, fontSize = 17, fontWeight = "bold" }),
  }
  if not pending and tab == "displays" then
    local changed = next(draft) ~= nil and not busy
    if changed then
      table.insert(toolbar, iconButton("restore", tr("reset"), function()
        draft = {}; localError = nil; revision += 1; render()
      end))
    end
    table.insert(toolbar, button(tr("preview"), preview, changed, true))
  end
  table.insert(toolbar, iconButton("refresh", tr("refresh"), function() send("view") end, not busy))
  table.insert(toolbar, iconButton("close", tr("close"), function() panel.close() end))
  local layout = { row(toolbar) }
  if pending then
    table.insert(layout, previewActions(pending))
  else
    local tabs = {}
    for _, name in ipairs({ "displays", "profiles" }) do
      table.insert(tabs, ui.button({ text = tr(name), flexGrow = 1, controlSize = "sm",
        variant = tab == name and "secondary" or "ghost", selected = tab == name,
        enabled = not busy, onClick = function() tab, localError = name, nil; render() end }))
    end
    table.insert(layout, row(tabs))
  end
  table.insert(layout, ui.scroll({ key = pending and "preview" or tab, gap = 13,
    height = pending and 375 or 480 }, children))
  panel.render(ui.column({ padding = 16, gap = 9 }, layout))
end

noctalia.state.watch("displayView", function(value)
  if type(value) ~= "table" then return end
  if value.pending and (not view.pending or view.pending.id ~= value.pending.id) then approved = false end
  if value.pending and not view.pending or view.pending and not value.pending then
    draft = {}; revision += 1
  end
  local dying = {}
  for name in pairs(draft) do if not (value.detected or {})[name] then table.insert(dying, name) end end
  for _, name in ipairs(dying) do draft[name] = nil end
  view = value
  render()
end)

function onOpen()
  opened = true
  tab = "displays"
  render()
  send("view")
end

function onClose()
  opened = false
  draft = {}
  revision += 1
end

function onKey(chord, pressed)
  if pressed and chord == "Escape" then panel.close(); return true end
  return false
end
