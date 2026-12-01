-- Forward native child-window mouse events to the comparison controller.
local mp = require 'mp'
local dragging = false
local function send(kind)
    local p = mp.get_property_native('mouse-pos') or {}
    mp.commandv('script-message', 'comparison-pointer', kind,
                tostring(p.x or 0), tostring(p.y or 0))
end
mp.add_forced_key_binding('MBTN_LEFT', 'comparison-left', function(event)
    if event.event == 'down' then
        dragging = true
        send('down')
    elseif event.event == 'up' then
        send('up')
        dragging = false
    elseif event.event == 'press' then
        send('down')
        send('up')
    end
end, {complex = true})
mp.add_forced_key_binding('MOUSE_MOVE', 'comparison-move', function()
    if dragging then send('move') end
end)
mp.add_forced_key_binding('MOUSE_LEAVE', 'comparison-leave', function()
    if dragging then send('up') end
    dragging = false
end)
