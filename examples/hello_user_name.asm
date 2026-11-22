.equ NAME_CAPACITY, 33
.text
.global _start
.extern puts, read_line
_start:
    la r1, prompt
    call puts
    la r1, name_buffer
    li r2, NAME_CAPACITY
    call read_line
    li r5, 2
    beq r2, r5, invalid_name
    la r1, greeting
    call puts
    la r1, name_buffer
    call puts
    la r1, ending
    call puts
    halt
invalid_name:
    la r1, error_message
    call puts
    halt

.data
prompt:
.asciz "What is your name?\n"
greeting:
.asciz "Hello, "
ending:
.asciz "!\n"
error_message:
.asciz "Invalid name.\n"

.bss
name_buffer:
.space NAME_CAPACITY
