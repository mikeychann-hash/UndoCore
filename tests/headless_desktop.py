"""Run the dashboard workflow in a Tcl event loop without a display.

This exercises real callbacks, jobs, storage and subprocesses. The widget
commands below are stand-ins for a small subset of Tk. They cannot validate
rendering, layout, platform behavior or even whether Tk accepts the widget
options. Run desktop_check.py with real Tk for the native integration test.
"""
import sys
from pathlib import Path


WIDGETS = r"""
namespace eval ttk {}
proc widget {type id args} {
    global props
    set props($id,type) $type
    set props($id,-state) normal
    set props($id,selection) {}
    set props($id,children) {}
    set props($id,text) ""
    foreach {key val} $args {set props($id,$key) $val}
    interp alias {} $id {} dispatch $id
    return $id
}
proc dispatch {id op args} {
    global props
    lassign $args a b
    switch -exact -- $op {
        cget {return $props($id,$a)}
        configure {
            foreach {key val} $args {set props($id,$key) $val}
        }
        invoke {
            if {$props($id,-state) ne "disabled"} {
                uplevel #0 $props($id,-command)
            }
        }
        exists {return [expr {$a in $props($id,children)}]}
        children {return $props($id,children)}
        insert {
            if {$props($id,type) eq "text"} {
                append props($id,text) $b
            } else {
                set row [dict get [lrange $args 2 end] -id]
                if {$row in $props($id,children)} {error "Duplicate row $row"}
                lappend props($id,children) $row
                return $row
            }
        }
        delete {
            if {$props($id,type) eq "text"} {set props($id,text) ""}
            if {$props($id,type) eq "ttk::treeview"} {
                foreach row $a {
                    set props($id,children) [lsearch -all -inline -not -exact $props($id,children) $row]
                }
            }
        }
        selection {
            if {$a eq "set"} {
                set props($id,selection) $b
                after idle [list $props($id,select)]
            }
            return $props($id,selection)
        }
        set {set props($id,text) $a}
        get {return $props($id,text)}
        yview {return {0 1}}
        create {return 1}
        column - heading - tag - focus - xview - see {return ""}
        default {error "Unsupported widget operation $op"}
    }
}
proc bind {id sequence script} {
    global props
    if {$sequence eq "<<TreeviewSelect>>"} {
        # Invoke the registered Tkinter callback without a native event.
        if {![regexp {\[([[:alnum:]_]+)} $script _ props($id,select)]} {
            error "Unknown Tkinter binding $script"
        }
    }
}
proc winfo {op args} {
    switch $op {
        ismapped {return 1}
        screenwidth - width {return 1200}
        screenheight - height {return 800}
        default {error "Unsupported winfo $op"}
    }
}
# An image name is enough for button and chart options in the controller test.
proc image {op args} {
    if {$op eq "create"} {
        set id [lindex $args 1]
        proc $id args {}
        return $id
    }
}

foreach type {button canvas frame label entry text toplevel ttk::treeview ttk::scrollbar ttk::combobox} {
    interp alias {} $type {} widget $type
}
widget frame .
foreach cmd {ttk::setTheme grid pack wm place destroy option grab ttk::style} {
    proc $cmd args {}
}
"""


def main():
    import tkinter as tk

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from desktop_check import exercise

    root = tk.Tcl()
    root.tk.eval(WIDGETS)
    exercise(root)
    print(f"Tcl {tk.TclVersion} controller checks passed with simulated widgets")


if __name__ == "__main__":
    main()
