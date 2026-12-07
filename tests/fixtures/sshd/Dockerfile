# A stand-in lab box for the ssh launcher's tests: sshd + the docker CLI, talking to the
# host's Docker through its socket, like a real lab box's runner does. Not for anything else.
FROM alpine:3.20
RUN apk add --no-cache openssh-server docker-cli bash \
 && ssh-keygen -A \
 && sed -i 's/^#\?PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config
COPY entrypoint.sh /entrypoint.sh
EXPOSE 22
ENTRYPOINT ["/bin/sh", "/entrypoint.sh"]
