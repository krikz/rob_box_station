# Компьютер человека, который ставит колонку впервые: curl, ssh — и всё.
FROM debian:bookworm-slim
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends curl openssh-client ca-certificates >/dev/null \
 && ssh-keygen -q -t ed25519 -N '' -f /root/.ssh/id_ed25519
