# bash completion for fileitlater
_fileitlater() {
    local cur=${COMP_WORDS[COMP_CWORD]} prev=${COMP_WORDS[COMP_CWORD-1]}
    COMPREPLY=()
    case $prev in
        run|preview)
            local name
            while IFS=$'\t' read -r name _; do
                [[ $name == "$cur"* ]] && COMPREPLY+=("$(printf '%q' "$name")")
            done < <(fileitlater list 2>/dev/null) ;;
        export|import) compopt -o default ;;
        uninstall) COMPREPLY=($(compgen -W "--purge --yes" -- "$cur")) ;;
        fileitlater)
            COMPREPLY=($(compgen -W "gui list preview run pause resume service-on service-off export import selftest demo uninstall" -- "$cur")) ;;
    esac
}
complete -F _fileitlater fileitlater
