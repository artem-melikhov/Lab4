.text
.global _start
.extern print_int

_start:
    li r1, 4
    call factorial
    call print_int
    halt

; r1 — неотрицательное n; результат возвращается в r1
factorial:
    push ra
    push r8
    mov r8, r1
    beq r1, r0, factorial_base
    addi r1, r1, -1
    call factorial
    mul r1, r1, r8
    j factorial_done
factorial_base:
    li r1, 1
factorial_done:
    pop r8
    pop ra
    ret
