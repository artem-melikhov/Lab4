.text
.global _start
.extern puts
_start:
    la r1, message
    call puts
    halt

.data
message:
.asciz "Hello, world!\n"
