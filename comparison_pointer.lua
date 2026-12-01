-- GPU divider dragging stays inside mpv; Python only receives UI state.
local mp = require 'mp'
local dragging = false
local fast_drag = false
local mode = ''
local position = 0.5
local fit = true
local dimensions = {}
local guide = mp.create_osd_overlay('ass-events')
local last_update = 0

for _, key in ipairs({'i','I'}) do
    mp.add_forced_key_binding(key,'comparison-in-'..key,function()
        mp.commandv('script-message','comparison-mark','in',tostring(mp.get_property_number('time-pos',0)))
    end)
end
for _, key in ipairs({'o','O'}) do
    mp.add_forced_key_binding(key,'comparison-out-'..key,function()
        mp.commandv('script-message','comparison-mark','out',tostring(mp.get_property_number('time-pos',0)))
    end)
end
mp.add_forced_key_binding('F11','comparison-fullscreen',function()
    mp.commandv('script-message','comparison-key','fullscreen')
end)
mp.add_forced_key_binding('ESC','comparison-escape',function()
    mp.commandv('script-message','comparison-key','escape')
end)
mp.add_forced_key_binding('SPACE','comparison-play-pause',function()
    mp.commandv('script-message','comparison-key','play')
end)
mp.add_forced_key_binding('TAB','comparison-switch-source',function()
    mp.commandv('script-message','comparison-key','switch')
end)
mp.add_forced_key_binding('MBTN_MID','comparison-reset-view',function()
    mp.commandv('script-message','comparison-key','reset')
end)
mp.add_forced_key_binding('LEFT','comparison-previous-frame',function()
    mp.commandv('script-message','comparison-key','previous')
end,{repeatable=true})
mp.add_forced_key_binding('RIGHT','comparison-next-frame',function()
    mp.commandv('script-message','comparison-key','next')
end,{repeatable=true})
local function wheel(steps)
    local p=mp.get_property_native('mouse-pos') or {}
    mp.commandv('script-message','comparison-wheel',tostring(steps),tostring(p.x or 0),tostring(p.y or 0))
end
mp.add_forced_key_binding('WHEEL_UP','comparison-zoom-in',function() wheel(1) end)
mp.add_forced_key_binding('WHEEL_DOWN','comparison-zoom-out',function() wheel(-1) end)

local function geometry()
    if mode ~= 'wipe' and mode ~= 'horizontal' then return nil end
    local d = dimensions
    if not d.w or not d.h then return nil end
    local left, top = d.ml or 0, d.mt or 0
    local right, bottom = d.w - (d.mr or 0), d.h - (d.mb or 0)
    local axis = mode == 'wipe' and left + (right-left)*position or top + (bottom-top)*position
    return {axis=axis, left=left, top=top, right=right, bottom=bottom, w=d.w, h=d.h}
end

local function draw()
    local g = geometry()
    if not g then guide:remove(); return end
    local limit = mode == 'wipe' and g.w or g.h
    if g.axis < 0 or g.axis > limit then guide:remove(); return end
    local axis = math.max(2, math.min(limit-2, g.axis))
    local x, y, points
    if mode == 'wipe' then
        local first, last = math.max(0,g.top), math.min(g.h,g.bottom)
        x,y=axis,(first+last)/2
        points=string.format('m %.2f %.2f l %.2f %.2f l %.2f %.2f l %.2f %.2f',
            axis-1,first,axis+1,first,axis+1,last,axis-1,last)
    else
        local first, last = math.max(0,g.left), math.min(g.w,g.right)
        x,y=(first+last)/2,axis
        points=string.format('m %.2f %.2f l %.2f %.2f l %.2f %.2f l %.2f %.2f',
            first,axis-1,last,axis-1,last,axis+1,first,axis+1)
    end
    local style='{\\an7\\pos(0,0)\\bord1.5\\shad0\\1c&H40CFFF&\\3c&H000000&\\p1}'
    local diamond=string.format('m %.2f %.2f l %.2f %.2f l %.2f %.2f l %.2f %.2f',
        x,y-13,x+13,y,x,y+13,x-13,y)
    guide.res_x,guide.res_y,guide.z=g.w,g.h,50
    guide.data=style..points..'{\\p0}\n'..style..diamond..'{\\p0}'
    guide:update()
end

local function update_position(force)
    local now=mp.get_time()
    if not force and now-last_update<1/120 then return end
    last_update=now
    local p=mp.get_property_native('mouse-pos') or {}
    local g=geometry()
    if not g then return end
    if mode=='wipe' then
        position=((p.x or 0)-g.left)/math.max(1,g.right-g.left)
    else
        position=((p.y or 0)-g.top)/math.max(1,g.bottom-g.top)
    end
    position=math.max(0,math.min(1,position))
    local options=mp.get_property_native('glsl-shader-opts') or {}
    options.cmp_position=string.format('%.9f',position)
    mp.set_property_native('glsl-shader-opts',options)
    draw()
    mp.commandv('script-message','comparison-fast-position',string.format('%.9f',position))
end

mp.register_script_message('comparison-guide',function(new_mode,new_position,new_fit)
    if mode~=new_mode then fast_drag=false; dragging=false end
    mode=new_mode
    fit=new_fit=='yes'
    if not fast_drag then position=tonumber(new_position) or position end
    draw()
end)
mp.observe_property('osd-dimensions','native',function(_,value)
    dimensions=value or {}
    draw()
end)

local function send(kind)
    local p = mp.get_property_native('mouse-pos') or {}
    mp.commandv('script-message', 'comparison-pointer', kind,
                tostring(p.x or 0), tostring(p.y or 0))
end
mp.add_forced_key_binding('MBTN_LEFT', 'comparison-left', function(event)
    if event.event == 'down' then
        dragging = true
        local p=mp.get_property_native('mouse-pos') or {}
        local g=geometry()
        local axis=mode=='wipe' and (p.x or 0) or (p.y or 0)
        fast_drag=g~=nil and (fit or math.abs(axis-g.axis)<=16)
        if fast_drag then
            mp.commandv('script-message','comparison-fast-drag','down')
            update_position(true)
        else send('down') end
    elseif event.event == 'up' then
        if fast_drag then
            update_position(true)
            mp.commandv('script-message','comparison-fast-drag','up')
        else send('up') end
        dragging = false
        fast_drag = false
    elseif event.event == 'press' then
        local g=geometry()
        if g and fit then update_position(true)
        else send('down'); send('up') end
    end
end, {complex = true})
mp.add_forced_key_binding('MOUSE_MOVE', 'comparison-move', function()
    if dragging then
        if fast_drag then update_position(false) else send('move') end
    end
end)
-- Windows captures the pressed button, so the matching MBTN_LEFT up ends
-- the gesture even outside the child window. Leaving the video must not
-- cancel an otherwise continuous drag at a boundary/letterbox edge.
