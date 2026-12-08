local view, draft = {}, {}
local selected, anchor, profile = nil, nil, nil
local profileName, chosenInternal = "", nil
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

local function input(key, value, callback)
  return ui.input({ key = key .. tostring(revision), value = tostring(value or ""),
    flexGrow = 1, controlSize = "sm", onChange = callback })
end

local function select(options, selectedIndex, callback)
  return ui.select({ options = options, selectedIndex = selectedIndex, onChange = callback,
    flexGrow = 1, controlSize = "sm" })
end

local function row(children)
  return ui.row({ gap = 8, align = "center" }, children)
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
  if not scale or scale <= 0 or scale > 10 then return nil end
  local transform = editState.transform or old.transform
  if transform == "90" or transform == "270" or transform == "flipped-90" or transform == "flipped-270" then w, h = h, w end
  return { x = tonumber(editState.x or old.x or 0), y = tonumber(editState.y or old.y or 0),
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
  local minX, maxX = math.huge, -math.huge
  for _, name in ipairs(names) do
    local state = view.current[name]
    if state.enabled then
      minX, maxX = math.min(minX, state.x), math.max(maxX, state.x + state.width)
      table.insert(items, { name = name, state = state })
    end
  end
  table.sort(items, function(a, b)
    if a.state.y == b.state.y then return a.state.x < b.state.x end
    return a.state.y < b.state.y
  end)
  local scale = math.min(.095, 510 / math.max(1, maxX - minX))
  local bands, cards = {}, {}
  local y, x
  for _, item in ipairs(items) do
    local state, name = item.state, item.name
    if y ~= state.y then
      cards = {}
      table.insert(bands, ui.row({ align = "start" }, cards))
      y, x = state.y, minX
    end
    if state.x > x then table.insert(cards, ui.spacer({ width = math.min(510, (state.x - x) * scale) })) end
    table.insert(cards, ui.column({ width = math.max(2, state.width * scale),
      height = math.min(150, math.max(26, state.height * scale)), justify = "center", align = "center",
      radius = 5, borderWidth = 1, border = name == selected and "primary" or "outline",
      fill = name == selected and "primary_container" or "surface_container",
      onClick = function() choose(name) end,
    }, state.width * scale >= 95 and { label(name), label(state.mode:match("^[^@]+")) } or { label(name) }))
    x = state.x + state.width
  end
  return ui.column({ gap = 4 }, bands)
end

local function details(name, names, controls)
  local output, old = view.detected[name], view.current[name]
  local fields = draft[name] or {}
  local enabled = fields.enabled
  if enabled == nil then enabled = old.enabled end
  local children = {
    label(name .. " · " .. (output.make or tr("unknown")) .. " · " .. (output.model or tr("unknown"))),
    label(output.serial and output.serial ~= "" and output.serial or tr("no_serial")),
    label(old.enabled and string.format("%s · %s · %d,%d · %d×%d", old.mode, old.scale, old.x, old.y, old.width, old.height) or tr("off")),
  }
  if not controls then return ui.column({ gap = 6 }, children) end
  table.insert(children, button(tr(enabled and "disable" or "enable"), function()
    edit(name, "enabled", not enabled); render()
  end))
  if not enabled then return ui.column({ gap = 6 }, children) end
  local modes, seen, index = {}, {}, 0
  for _, mode in ipairs(output.modes) do
    local value = modeString(mode)
    if not seen[value] then
      if value == (fields.mode or old.mode) then index = #modes end
      seen[value] = true
      table.insert(modes, value)
    end
  end
  table.insert(children, row({ label(tr("mode")), select(modes, index, function(i)
    edit(name, "mode", modes[tonumber(i) + 1]); render()
  end) }))
  table.insert(children, row({ label(tr("scale")), input("scale", fields.scale or old.scale or 1,
    function(value) edit(name, "scale", value) end) }))
  table.insert(children, row({ label("X"), input("x", fields.x or old.x,
    function(value) edit(name, "x", value) end), label("Y"), input("y", fields.y or old.y,
    function(value) edit(name, "y", value) end) }))
  local anchors = {}
  for _, other in ipairs(names) do
    if other ~= name and view.current[other].enabled then table.insert(anchors, other) end
  end
  if #anchors > 0 then
    anchor = table.find(anchors, anchor) and anchor or anchors[1]
    table.insert(children, row({ label(tr("relative_to")), select(anchors, table.find(anchors, anchor) - 1, function(i)
      anchor = anchors[tonumber(i) + 1]; render()
    end) }))
    local directions = {}
    for _, side in ipairs({ "left", "right", "above", "below" }) do
      table.insert(directions, button(tr(side), function() align(side) end))
    end
    table.insert(children, row(directions))
  else
    table.insert(children, label(tr("single")))
  end
  local angle = table.find(transforms, fields.transform or old.transform or "normal")
  if angle then
    table.insert(children, row({ label(tr("rotation")), select({ "0°", "90°", "180°", "270°" }, angle - 1,
      function(i) edit(name, "transform", transforms[tonumber(i) + 1]); render() end) }))
  end
  if output.vrr_supported then
    local vrr = if fields.vrr == nil then old.vrr else fields.vrr
    table.insert(children, button(tr(vrr and "vrr_disable" or "vrr_enable"), function()
      edit(name, "vrr", not vrr); render()
    end))
  end
  return ui.column({ gap = 6 }, children)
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
  local children = { label(tr("profiles")), row({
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
  table.insert(children, row({ input("profile-name", profileName, function(value) profileName = value end),
    button(tr("save_profile"), function() send("saveProfile", { name = profileName }) end) }))
  if custom then
    table.insert(children, row({
      button(tr("overwrite_profile"), function() send("saveProfile", { name = list[index], old = list[index] }) end),
      button(tr("rename_profile"), function() send("renameProfile", { name = profileName, old = list[index] }) end),
      button(tr("delete_profile"), function() send("deleteProfile", { old = list[index] }) end),
    }))
  end
  return ui.column({ gap = 6 }, children)
end

render = function()
  if not opened then return end
  local names = sortedKeys(view.detected or {})
  if not selected or not (view.detected or {})[selected] then selected = names[1] end
  local pending = view.pending
  local controls = not pending and view.status ~= "applying"
  local children = {}
  if #names > 0 then
    table.insert(children, diagram(names))
    table.insert(children, select(names, (table.find(names, selected) or 1) - 1,
      function(i) choose(names[tonumber(i) + 1]) end))
    table.insert(children, details(selected, names, controls))
    if controls then
      table.insert(children, row({
        button(tr("reset"), function() draft = {}; localError = nil; revision += 1; render() end),
        button(tr("preview"), preview, next(draft) ~= nil, true),
      }))
      table.insert(children, ui.separator({ spacing = 6 }))
      table.insert(children, profiles(names))
    end
  else
    table.insert(children, label(tr("no_outputs")))
  end
  local footer = { label(tr("status." .. (localError or view.status or "ready"))) }
  if view.detail and view.detail ~= "" then table.insert(footer, label(view.detail)) end
  if view.profileMismatch and view.profileMismatch ~= "" then table.insert(footer, label(tr("unmatched") .. " " .. view.profileMismatch)) end
  if pending then
    local needsApproval = #(pending.approvals or {}) > 0
    table.insert(footer, label(tr("revert_in") .. " " .. tostring(pending.remaining or 0) .. " s"))
    if needsApproval then
      table.insert(footer, label(tr("append_to") .. "\n" .. table.concat(pending.approvals, "\n")))
      table.insert(footer, button(tr(approved and "approved" or "approve"), function()
        approved = not approved; render()
      end))
    end
    table.insert(footer, row({
      button(tr("restore"), function() send("restore", { payload = { id = pending.id } }) end,
        view.status ~= "applying"),
      button(tr("keep"), function() send("keep", { payload = { id = pending.id, approved = approved } }) end,
        view.status ~= "applying" and (not needsApproval or approved), true),
    }))
  end
  panel.render(ui.column({ padding = 14, gap = 10 }, {
    row({ ui.label({ text = tr("title"), flexGrow = 1, fontWeight = "bold" }),
      button(tr("refresh"), function() send("view") end, view.status ~= "applying") }),
    ui.scroll({ height = pending and 410 or 498, gap = 10 }, children),
    ui.column({ gap = 6 }, footer),
  }))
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
  render()
  send("view")
end

function onClose()
  opened = false
  draft = {}
  revision += 1
end
